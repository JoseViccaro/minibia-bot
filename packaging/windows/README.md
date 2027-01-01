# VitaShield para Windows (primera versión)

Cura solo con el juego al frente. Si el juego no está al frente o no
se lee tu vida con confianza, no pulsa nada y el panel dice por qué.

## Instalar

1. Necesitas Python 3.9 o superior. Si no lo tienes, instálalo desde
   python.org marcando **Add python.exe to PATH**.
2. Descomprime el zip y haz doble clic en **Instalar VitaShield.bat**.
   Si Windows SmartScreen avisa porque no está firmado: **Más
   información > Ejecutar de todas formas**.
3. El instalador descarga el código verificado, lo instala en
   `%LOCALAPPDATA%\VitaShield`, crea **VitaShield.bat** y **Parar
   VitaShield.bat** en el Escritorio y abre el panel. Tus personajes
   se conservan al reinstalar; una instalación nueva arranca limpia.

## Primera prueba

1. Abre el juego en Chrome, maximizado, con las barras de vida y
   maná visibles y la pestaña del juego activa.
2. En el panel **VITASHIELD**, **Configurar mi personaje**: tu
   personaje, tu tecla de curación y tu umbral. Confirma.
3. Pulsa **Iniciar** y trae el juego al frente. Debe salir el aviso
   verde «Curación lista: … curo solo con F…» con tu tecla.
4. Primera prueba con un bicho suave que no mate rápido: al bajar
   del umbral debe curar con tu tecla.

Si no cura, en PowerShell pega esto y comparte lo que salga:

```powershell
Select-String -Path "$env:LOCALAPPDATA\VitaShield\runtime\logs\bot.log" -Pattern 'Heal press|Heal dispatch|Capture region' | Select-Object -Last 15
```

## Actualizar

Desde el panel: Control > **Buscar actualización** > **Actualizar
ahora**. No hace falta otro zip para los arreglos de esta rama.
