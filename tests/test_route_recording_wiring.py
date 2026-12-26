import unittest
from core.models import GameState, PerceptionQuality, PlayerState, Position, SubsystemQuality
from mapping.route_models import Route, Waypoint
from mapping.route_recorder import RouteRecorder
from perception.base import PerceptionTick
from ui.coordinator import AgentCoordinator

class FakePerception:
    def __init__(self): self.calibrated=[]
    def calibrate_position(self,pos,source="manual"): self.calibrated.append((pos,source))
class FakeAgent:
    def __init__(self): self.perception=FakePerception(); self.loaded=None
    def load_route(self,route): self.loaded=route

def tick(pos,reliable=True):
    q=PerceptionQuality(position=SubsystemQuality.ok() if reliable else SubsystemQuality.unknown("position_not_calibrated"))
    gs=GameState(timestamp=0,player=PlayerState(position=pos,hp=100,max_hp=100,mana=100,max_mana=100),perception_quality=q)
    return PerceptionTick(game_state=gs,frame=None,timestamp=0,capture_latency_ms=0)

class WiringTest(unittest.TestCase):
    def setUp(self):
        self.agent=FakeAgent(); self.coord=AgentCoordinator.__new__(AgentCoordinator)
        self.coord.agent=self.agent; self.coord.route_recorder=RouteRecorder(); self.coord._record_origin_calibrated=False
        self.coord.route_recorder.start_recording("cave")
    def test_uncalibrated_anchors_relative_origin_then_records(self):
        self.coord._feed_route_recorder(tick(Position(100,100,7),reliable=False))
        self.assertEqual(self.agent.perception.calibrated[0][0],Position(0,0,7))
        self.coord._feed_route_recorder(tick(Position(0,0,7)))
        self.coord._feed_route_recorder(tick(Position(20,0,7)))
        self.assertEqual(len(self.coord.route_recorder.waypoints),2)
    def test_unreliable_never_recorded(self):
        self.coord._record_origin_calibrated=True
        self.coord._feed_route_recorder(tick(Position(5,5,7),reliable=False))
        self.assertEqual(len(self.coord.route_recorder.waypoints),0)
if __name__=="__main__": unittest.main()
