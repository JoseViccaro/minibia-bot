"""Optional OCR boundary for battle-list and chat perception.

OCR is deliberately an injected, optional dependency.  The core bot and
its CI suite must run without Tesseract; detectors receive an
:class:`OCRReader` and degrade honestly (UNKNOWN/DEGRADED quality, no
invented names or messages) when it is unavailable.

The production reader uses ``pytesseract`` (in the ``perception``
extra) plus the system ``tesseract`` binary.  Tests inject fakes, so no
test depends on a real OCR engine being installed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Protocol, Tuple


@dataclass(frozen=True)
class OCRReading:
    """One OCR attempt over an image crop."""

    text: str = ""
    confidence: Optional[float] = None  # 0..1 when the engine reports it
    available: bool = True
    reason: Optional[str] = None

    @property
    def lines(self) -> Tuple[str, ...]:
        return tuple(
            line.strip() for line in self.text.splitlines() if line.strip()
        )

    @classmethod
    def unavailable(cls, reason: str) -> "OCRReading":
        return cls(text="", confidence=None, available=False, reason=reason)


class OCRReader(Protocol):
    """Anything that can OCR an image crop (numpy array, list or PIL)."""

    @property
    def available(self) -> bool:
        ...

    @property
    def unavailable_reason(self) -> Optional[str]:
        ...

    def read(self, image: Any, *, psm: Optional[int] = None) -> OCRReading:
        ...


class UnavailableOCRReader:
    """Reader used when OCR is disabled or not installed."""

    def __init__(self, reason: str = "ocr_unavailable") -> None:
        self._reason = reason

    @property
    def available(self) -> bool:
        return False

    @property
    def unavailable_reason(self) -> Optional[str]:
        return self._reason

    def read(self, image: Any, *, psm: Optional[int] = None) -> OCRReading:
        return OCRReading.unavailable(self._reason)


def to_pil_image(image: Any):
    """Convert numpy/list/PIL crops to a PIL image, or return None."""
    if image is None:
        return None
    try:
        from PIL import Image
    except Exception:
        return None
    if isinstance(image, Image.Image):
        return image
    try:
        if hasattr(image, "shape"):  # numpy-like
            import numpy as np

            array = np.asarray(image)
            if array.ndim == 2:
                return Image.fromarray(array.astype("uint8"), mode="L")
            if array.ndim == 3 and array.shape[2] >= 3:
                return Image.fromarray(array[:, :, :3].astype("uint8"), mode="RGB")
            return None
        if isinstance(image, (list, tuple)) and image:
            import numpy as np

            array = np.asarray(image)
            if array.ndim == 3 and array.shape[2] >= 3:
                return Image.fromarray(array[:, :, :3].astype("uint8"), mode="RGB")
            if array.ndim == 2:
                return Image.fromarray(array.astype("uint8"), mode="L")
    except Exception:
        return None
    return None


class TesseractOCRReader:
    """pytesseract-backed reader; availability is probed lazily once."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        language: str = "eng",
        default_psm: int = 6,
        upscale: int = 2,
    ) -> None:
        self.enabled = enabled
        self.language = language or "eng"
        self.default_psm = default_psm
        self.upscale = max(1, int(upscale))
        self._available: Optional[bool] = None
        self._reason: Optional[str] = None

    @property
    def available(self) -> bool:
        if self._available is None:
            self._probe()
        return bool(self._available)

    @property
    def unavailable_reason(self) -> Optional[str]:
        if self._available is None:
            self._probe()
        return self._reason

    def _probe(self) -> None:
        if not self.enabled:
            self._available = False
            self._reason = "ocr_disabled"
            return
        try:
            import pytesseract
        except Exception:
            self._available = False
            self._reason = "ocr_unavailable:pytesseract_not_installed"
            return
        try:
            from PIL import Image  # noqa: F401
        except Exception:
            self._available = False
            self._reason = "ocr_unavailable:pillow_not_installed"
            return
        try:
            pytesseract.get_tesseract_version()
        except Exception:
            self._available = False
            self._reason = "ocr_unavailable:tesseract_binary_not_found"
            return
        self._available = True
        self._reason = None

    def read(self, image: Any, *, psm: Optional[int] = None) -> OCRReading:
        if not self.available:
            return OCRReading.unavailable(self._reason or "ocr_unavailable")
        pil = to_pil_image(image)
        if pil is None:
            return OCRReading(
                text="", confidence=0.0, available=True,
                reason="ocr_unsupported_image",
            )
        try:
            import pytesseract

            prepared = self._prepare(pil)
            config = f"--psm {int(psm if psm is not None else self.default_psm)}"
            text = pytesseract.image_to_string(
                prepared, lang=self.language, config=config
            )
            confidence = self._mean_confidence(pytesseract, prepared, config)
            return OCRReading(
                text=(text or "").strip(), confidence=confidence, available=True
            )
        except Exception as exc:  # engine error is data, not a crash
            return OCRReading(
                text="", confidence=0.0, available=True,
                reason=f"ocr_error:{type(exc).__name__}",
            )

    def _prepare(self, pil):
        """Value-channel, upscale and binarise light-on-dark UI text.

        Battle/chat text is coloured (green names, orange chat, grey
        level lines): plain luminance pushes saturated green/orange
        and mid-grey toward the threshold and strokes vanish, which
        showed up as persistent low OCR confidence at Retina
        logical scale.  The per-pixel max channel (HSV value) keeps
        coloured strokes bright against the dark panel.
        """
        from PIL import Image, ImageOps

        if pil.mode in ("RGB", "RGBA"):
            channels = pil.convert("RGB").split()
            gray = channels[0]
            for channel in channels[1:]:
                gray = _channel_max(gray, channel)
        else:
            gray = pil.convert("L")
        # Small row crops (battle rows ~67px at 1470 wide) need more
        # than 2x for Tesseract; scale so height reaches ~160px.
        factor = self.upscale
        if gray.height > 0 and gray.height * factor < 160:
            factor = min(4, max(factor, -(-160 // gray.height)))
        if factor > 1:
            gray = gray.resize(
                (gray.width * factor, gray.height * factor),
                Image.LANCZOS,
            )
        # Game UI text is light on dark; Tesseract wants dark on light.
        # Cheap mean via histogram.
        hist = gray.histogram()
        total = max(1, sum(hist))
        mean = sum(i * count for i, count in enumerate(hist)) / total
        if mean < 128:
            gray = ImageOps.invert(gray)
        # Soft threshold: keep anti-aliased strokes, drop panel texture.
        return gray.point(lambda px: 0 if px < 160 else 255)

    def _mean_confidence(self, pytesseract, prepared, config) -> Optional[float]:
        try:
            data = pytesseract.image_to_data(
                prepared,
                lang=self.language,
                config=config,
                output_type=pytesseract.Output.DICT,
            )
            values = []
            for raw in data.get("conf", []):
                try:
                    value = float(raw)
                except (TypeError, ValueError):
                    continue
                if value >= 0:
                    values.append(value / 100.0)
            if values:
                return sum(values) / len(values)
        except Exception:
            pass
        return None


def _channel_max(a, b):
    """Per-pixel maximum of two L-mode images."""
    from PIL import ImageChops

    return ImageChops.lighter(a, b)


class VisionOCRReader:
    """Apple Vision OCR via the optional ``ocrmac`` package (macOS).

    Native Vision is far faster and more accurate on small coloured
    UI text than Tesseract, which was the tick bottleneck live
    (battle degraded on most ticks). Same OCRReader contract; any
    failure degrades honestly.
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self._available: Optional[bool] = None
        self._reason: Optional[str] = None

    @property
    def available(self) -> bool:
        if self._available is None:
            self._probe()
        return bool(self._available)

    @property
    def unavailable_reason(self) -> Optional[str]:
        if self._available is None:
            self._probe()
        return self._reason

    def _probe(self) -> None:
        if not self.enabled:
            self._available = False
            self._reason = "ocr_disabled"
            return
        try:
            import ocrmac  # noqa: F401
        except Exception:
            self._available = False
            self._reason = "ocr_unavailable:ocrmac_not_installed"
            return
        self._available = True
        self._reason = None

    def read(self, image: Any, *, psm: Optional[int] = None) -> OCRReading:
        if not self.available:
            return OCRReading.unavailable(self._reason or "ocr_unavailable")
        pil = to_pil_image(image)
        if pil is None:
            return OCRReading(text="", confidence=0.0, available=True,
                              reason="ocr_unsupported_image")
        try:
            from ocrmac import ocrmac as _ocrmac

            if pil.mode != "RGB":
                pil = pil.convert("RGB")
            # Vision wants dark-on-light less than Tesseract; feed the
            # crop as-is but upscaled so small rows read reliably.
            if pil.height > 0 and pil.height < 160:
                factor = min(4, -(-160 // pil.height))
                pil = pil.resize(
                    (pil.width * factor, pil.height * factor))
            annotations = _ocrmac.OCR(pil).recognize()
            lines = []
            confidences = []
            for item in annotations or []:
                # ocrmac: (text, confidence, bbox)
                text = str(item[0]).strip()
                if text:
                    lines.append(text)
                try:
                    confidences.append(float(item[1]))
                except Exception:
                    pass
            confidence = (
                sum(confidences) / len(confidences) if confidences else None
            )
            return OCRReading(
                text="\n".join(lines), confidence=confidence, available=True)
        except Exception as exc:
            return OCRReading(
                text="", confidence=0.0, available=True,
                reason=f"ocr_error:{type(exc).__name__}",
            )


def ocr_engine_name(reader: Any) -> str:
    """Human/log name of the active OCR engine + availability.

    Live diagnosis: battle degraded 96/99 ticks with no clue in the
    log whether Apple Vision (ocrmac) was even installed.
    """
    if isinstance(reader, VisionOCRReader):
        name = "apple-vision(ocrmac)"
    elif isinstance(reader, TesseractOCRReader):
        name = "tesseract"
    elif isinstance(reader, UnavailableOCRReader):
        name = "none"
    else:
        name = type(reader).__name__
    if reader.available:
        return f"{name} available"
    return f"{name} unavailable ({reader.unavailable_reason})"


def default_ocr_reader(
    *, enabled: bool = True, language: str = "eng"
) -> OCRReader:
    """Production OCR reader: Apple Vision on macOS when available.

    Falls back to Tesseract elsewhere / when ocrmac is not installed,
    so behaviour never regresses below the previous engine.
    """
    import sys

    if enabled and sys.platform == "darwin":
        vision = VisionOCRReader(enabled=enabled)
        if vision.available:
            return vision
    return TesseractOCRReader(enabled=enabled, language=language)
