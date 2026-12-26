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

def tick(pos,quality=None):
    q=PerceptionQuality(position=quality or SubsystemQuality.ok())
    gs=GameState(timestamp=0,player=PlayerState(position=pos,hp=100,max_hp=100,mana=100,max_mana=100),perception_quality=q)
    return PerceptionTick(game_state=gs,frame=None,timestamp=0,capture_latency_ms=0)

UNKNOWN=SubsystemQuality.unknown("position_not_calibrated")
DRIFT=SubsystemQuality.degraded("position_drift_too_high",confidence=0.43)

class WiringTest(unittest.TestCase):
    def setUp(self):
        self.agent=FakeAgent(); self.coord=AgentCoordinator.__new__(AgentCoordinator)
        self.coord.agent=self.agent; self.coord.route_recorder=RouteRecorder(); self.coord._record_origin_calibrated=False
        self.coord.route_recorder.start_recording("cave")
    def test_uncalibrated_anchors_relative_origin_then_records(self):
        self.coord._feed_route_recorder(tick(Position(100,100,7),UNKNOWN))
        self.assertEqual(self.agent.perception.calibrated[0][0],Position(0,0,7))
        self.assertEqual(len(self.coord.route_recorder.waypoints),0)
        self.coord._feed_route_recorder(tick(Position(0,0,7)))
        self.coord._feed_route_recorder(tick(Position(20,0,7)))
        # Dense recording: waypoint every 3 tiles along the 20-tile
        # segment (0,3,6,9,12,15,18,20), not one sparse jump.
        self.assertEqual(len(self.coord.route_recorder.waypoints),8)
    def test_unknown_and_failed_never_recorded(self):
        self.coord._record_origin_calibrated=True
        self.coord._feed_route_recorder(tick(Position(5,5,7),UNKNOWN))
        self.coord._feed_route_recorder(
            tick(Position(5,5,7),SubsystemQuality.failed("capture_error")))
        self.assertEqual(len(self.coord.route_recorder.waypoints),0)
    def test_degraded_drift_estimate_records_live_walk_and_stop_saves(self):
        # Live 2026-12-26: odometry tracked (0,0) -> (-7,-2) ->
        # (-10,6) -> (10,8) on clear shifts while drift hit 2.25;
        # gating on strict reliability kept 1 waypoint, stop 422.
        walk=[(0,0),(-1,0),(-2,0),(-4,-1),(-6,-2),(-7,-2),(-7,1),
              (-8,2),(-10,3),(-10,6),(-8,7),(-6,8),(-3,8),(0,8),
              (2,8),(4,8),(6,8),(9,8),(10,8)]
        for x,y in walk:
            self.coord._feed_route_recorder(tick(Position(x,y,7),DRIFT))
        route=self.coord.route_recorder.stop_recording()
        self.assertGreaterEqual(len(route.waypoints),2)
        self.assertEqual(route.waypoints[0].position,Position(0,0,7))
        self.assertEqual(route.waypoints[-1].position,Position(10,8,7))
if __name__=="__main__": unittest.main()
