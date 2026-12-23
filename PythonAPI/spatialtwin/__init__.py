"""spatialtwin: the Python API of the Valdrada simulator (formerly the valdrada package).

    import spatialtwin
    client = spatialtwin.Client("127.0.0.1", 2000)
    world = client.get_world()

Frames: ENU metres (x east, y north, z up) from 40.7831 N, 73.9712 W; Rotation(pitch, yaw, roll) in degrees with yaw
counter-clockwise from east. Attachments: x forward, y left, z up. See docs/reference/python-api/ for the full reference.
"""
__version__ = "0.3.0"

from .geometry import BoundingBox, GeoLocation, Location, Rotation, Transform, Vector3D
from .transport import SpatialTwinError, ValdradaError, BoundlessError, ConnectionClosed   # the last two: former class names
from .actors import Actor, Sensor, Spectator, Vehicle, VehicleControl, Walker, WalkerAIController, WalkerControl
from .world import (ActorBlueprint, ActorList, BlueprintLibrary, Building, BuildingList, Junction, JunctionArm, Map, RoadSegment, TrafficLightState, Waypoint,
                    WeatherParameters, World, WorldSettings, WorldSnapshot)
from .sensor_data import (BoundingBoxes, DepthImage, Image, InstanceSegmentationImage, ObjectLabel, RadarCIR,
                          SemanticSegmentationImage, SensorData)
from .map2d import Map2D
from .client import Client, RendererInfo
from . import radar, util

__all__ = [
    "Actor", "ActorBlueprint", "ActorList", "BlueprintLibrary", "BoundingBox", "BoundingBoxes", "Building", "BuildingList", "SpatialTwinError", "ValdradaError", "BoundlessError", "Client",
    "ConnectionClosed", "DepthImage", "GeoLocation", "Image", "InstanceSegmentationImage", "Junction", "JunctionArm",
    "Location", "Map", "Map2D", "ObjectLabel", "RadarCIR", "RendererInfo", "RoadSegment", "Rotation", "SemanticSegmentationImage", "Sensor", "SensorData", "Spectator",
    "TrafficLightState", "Transform", "Vector3D", "Vehicle", "VehicleControl", "Walker", "WalkerAIController",
    "WalkerControl", "Waypoint", "WeatherParameters", "World", "WorldSettings", "WorldSnapshot", "radar", "util",
]
