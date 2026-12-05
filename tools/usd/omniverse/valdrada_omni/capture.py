"""The capture half of the renderer: one cached camera, one render product, one Replicator step per render.capture.

Runs inside Kit only (`omni`, `pxr` imported inside the class methods; numpy at module level). The camera pose comes
from the capture's `camera` block, already in this stage's frame (metres, x east, y up, z south); USD cameras look
down -Z with +Y up like the protocol's three.js camera, so the quaternion applies as it is. `fov_y_deg` + `aspect`
become a focal length over a fixed horizontal aperture (S1 measured that RTX 4.5 uses the horizontal aperture and the
render product's aspect for the projection, and that square pixels, i.e. fy = fx, reproduce it).

One render product is kept at the requested size and only re-created when the size changes; the conversion to the
protocol planes is `rgba8`, `class_u8`, `instance_rgba8` and `<f4` depth with `depth_max`, rows top to bottom. The
instance plane and labels come from Replicator's `instance_id_segmentation_fast` annotator (the GPU-reduction form of
`instance_id_segmentation`) on the same product (labels.py);
it is attached lazily, the first time a capture asks for `instance` or `labels`, so an RGB-only run keeps M0's cost.
A capture that asks for an output this renderer does not draw (`albedo`, `normal`) is answered with
`unsupported_output`.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np

from . import protocol
from . import labels as labels_mod
from .client import CaptureReply

SERVED = ("rgb", "semantic", "instance", "depth", "labels")
UNSUPPORTED = ("albedo", "normal")
CLASSES_JSON = Path(__file__).resolve().parent.parent / "semantic_classes.json"

H_APERTURE = 20.955          # mm; S1's camera (fov_y 55 deg on 1280x720 gave fx = 691.55 px with it)
DEFAULT_SIZE = (1280, 720)
DEFAULT_NEAR = 0.1
DEFAULT_FAR = 20000.0

# Debug-only: serve the previous capture's depth buffer instead of the current one, so check_step0's negative
# control can prove its classifier reports a lag (set inside the Kit host as VALDADA_DEBUG_STALE_DEPTH=1).
STALE_DEPTH_ENV = "VALDADA_DEBUG_STALE_DEPTH"


def _frame_ok(data: dict) -> bool:
    """Are the three plane sources of one frame non-empty (the first frames of a new product can be empty)?"""
    sem = data.get("semantic")
    try:
        return (np.asarray(data.get("rgb")).size > 0 and np.asarray(data.get("depth")).size > 0
                and isinstance(sem, dict) and np.asarray(sem.get("data")).size > 0)
    except Exception:                                          # noqa: BLE001 - missing keys read as empty
        return False


def load_class_table(path: Path | str = CLASSES_JSON) -> tuple[dict[int, str], dict[str, int]]:
    """The 37-class protocol table: id -> name and name -> id (tools/usd/omniverse/semantic_classes.json)."""
    rows = json.loads(Path(path).read_text())
    by_id = {int(row["id"]): str(row["name"]) for row in rows}
    by_name = {name: cid for cid, name in by_id.items()}
    if not by_id or 0 not in by_id:
        raise ValueError(f"{path}: not the protocol class table (no id 0)")
    return by_id, by_name


class Capturer:
    """Replicator capture handler for RendererClient: callable with a protocol.CaptureRequest."""

    def __init__(self, *, log=print, rt_subframes: int = 2, class_table: Path | str = CLASSES_JSON,
                 camera_path: str = "/Valdrada/Sensors/CaptureCam", max_size: tuple[int, int] = (3840, 2160),
                 label_source: str = "instance", amodal_enabled: bool = False):
        self.log = log
        self.rt_subframes = int(rt_subframes)
        self.camera_path = camera_path
        self.max_size = (int(max_size[0]), int(max_size[1]))
        self.by_id, self.by_name = load_class_table(class_table)
        self.sky_id = self.by_name.get("sky", 1)
        self.unlabelled_id = 0
        self.stage = None
        self.camera = None
        self.xform_attr = None
        self.rp = None
        self.rp_path = None
        self.annotators: dict = {}
        self.labels = labels_mod.LabelState()
        self.labels.amodal_enabled = bool(amodal_enabled)
        self.label_source = str(label_source or "instance")
        self.width = 0
        self.height = 0
        self.new_product = False
        self.warmup_ms: float | None = None
        self.first_capture_ms: float | None = None
        self.captures = 0
        self.stale_depth_debug = os.environ.get(STALE_DEPTH_ENV, "").strip().lower() in ("1", "true", "yes", "on")
        self._prev_depth: np.ndarray | None = None
        if self.stale_depth_debug:
            self.log(f"capture     : DEBUG {STALE_DEPTH_ENV}=1: depth is served one capture behind")

    # ---------------------------------------------------------------- Kit setup
    def attach_stage(self, stage) -> None:
        """Create the single camera prim on the session layer (the scene layers are read-only)."""
        from pxr import Usd, UsdGeom

        self.stage = stage
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            cam = UsdGeom.Camera.Define(stage, self.camera_path)
            cam.CreateProjectionAttr("perspective")
            cam.GetClippingRangeAttr().Set((DEFAULT_NEAR, DEFAULT_FAR))
        op = cam.AddTransformOp()
        self.camera = cam
        self.xform_attr = op.GetAttr()

    def _validate_size(self, width: int, height: int, label: str) -> None:
        if width <= 0 or height <= 0:
            raise ValueError(f"{label}: size {width}x{height}")
        if width > self.max_size[0] or height > self.max_size[1]:
            raise ValueError(f"{label}: {width}x{height} above max {self.max_size[0]}x{self.max_size[1]}")

    def _ensure_product(self, width: int, height: int) -> None:
        import omni.replicator.core as rep

        if self.rp is not None and (width, height) == (self.width, self.height):
            self.new_product = False
            return
        if self.rp is not None:
            self._destroy_product()
        self.width, self.height = int(width), int(height)
        rp = rep.create.render_product(self.camera_path, (self.width, self.height))
        self.rp = rp
        self.rp_path = getattr(rp, "path", None) or str(rp)
        rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        depth = rep.AnnotatorRegistry.get_annotator("distance_to_image_plane")
        semantic_types = ["class"] + (["valdrada_key"] if self.label_source == "semantic" else [])
        semantic = rep.AnnotatorRegistry.get_annotator(
            "semantic_segmentation", init_params={"colorize": False, "semanticTypes": semantic_types})
        self.annotators = {"rgb": rgb, "depth": depth, "semantic": semantic}
        for ann in self.annotators.values():
            ann.attach(rp)
        self.new_product = True
        self.log(f"capture    : render product {self.rp_path} at {self.width}x{self.height}")

    def _ensure_instance_annotator(self) -> bool:
        """Attach `instance_id_segmentation_fast` to the one cached product (lazily, on the first label capture)."""
        import omni.replicator.core as rep

        if "instance" in self.annotators:
            return False
        if self.rp is None:
            raise RuntimeError("instance annotator needs a render product")
        ann = rep.AnnotatorRegistry.get_annotator("instance_id_segmentation_fast", init_params={"colorize": False})
        ann.attach(self.rp)
        self.annotators["instance"] = ann
        self.log(f"capture    : instance_id_segmentation_fast attached to {self.rp_path} (same render product)")
        return True

    def _destroy_product(self) -> None:
        for ann in self.annotators.values():
            try:
                ann.detach()
            except Exception:                                  # noqa: BLE001 - detaching twice is harmless
                pass
        rp, path = self.rp, self.rp_path
        self.rp = self.rp_path = None
        self.annotators = {}
        # 1.11.35 returns a HydraTexture from create.render_product; destroy() disables the texture, drops the
        # SyntheticData node graph and removes the /Render/... prim (tests/test_create.py does exactly this).
        done = False
        try:
            if hasattr(rp, "destroy"):
                rp.destroy()
                done = True
        except Exception as exc:                               # noqa: BLE001
            self.log(f"capture    : render product destroy failed ({exc!r})")
        if done:
            self.log(f"capture    : destroyed render product {path}")
        else:
            self.log(f"capture    : WARNING: could not destroy render product {path}; it keeps rendering")

    def pose_from_scene_camera(self, path: str = "/Cam") -> bool:
        """Pose the capture camera like the scene's own camera, so the warm-up renders the block (and compiles it)."""
        from pxr import Usd, UsdGeom

        if self.stage is None:
            return False
        prim = self.stage.GetPrimAtPath(path)
        if not prim or not prim.IsA(UsdGeom.Camera):
            return False
        matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        self.xform_attr.Set(matrix)
        src = UsdGeom.Camera(prim)
        for getter, name in (("GetFocalLengthAttr", "focalLength"), ("GetHorizontalApertureAttr", "horizontalAperture"),
                             ("GetVerticalApertureAttr", "verticalAperture"), ("GetClippingRangeAttr", "clippingRange")):
            value = getattr(src, getter)().Get()
            if value is not None:
                getattr(self.camera, getter)().Set(value)
        self.log(f"capture    : warm-up pose copied from {path}")
        return True

    def warmup(self, width: int = DEFAULT_SIZE[0], height: int = DEFAULT_SIZE[1]) -> float:
        """Create the product once and render one throw-away frame, so the first capture does not pay the compile."""
        self._ensure_product(width, height)
        self.log(f"capture    : warm-up step on a new {width}x{height} product "
                 f"(first render; a cold PSO/MDL cache can take minutes)")
        t0 = time.perf_counter()
        self._step()
        self.warmup_ms = (time.perf_counter() - t0) * 1000.0
        self.log(f"capture    : warm-up step {self.warmup_ms:.0f} ms")
        return self.warmup_ms

    # ---------------------------------------------------------------- per-capture Kit calls
    def settle(self, width: int, height: int) -> float:
        """Render one throwaway frame so newly created prims have been through a render before Fabric attaches them.

        `FabricWriter`/`FabricSkelWriter` only see prims that existed when `Usd.Stage.Attach` ran, and S3 requires
        that attach after the prims have been rendered once. A capture's own step is the first render of a just-added
        prim, so an attach after it cannot put the prim in that capture (the conformance run's one-frame miss). The
        host calls this before the capture's own step, then `writer.rendered()` + `writer.sync()`; the attach replays
        every active prim's newest pose, so the capture that follows draws the prim at the tick's pose. On a new
        render product this is also its warm-up render, not an extra one.
        """
        t0 = time.perf_counter()
        self._validate_size(int(width), int(height), "settle")
        created = self.rp is None or (int(width), int(height)) != (self.width, self.height)
        self._ensure_product(int(width), int(height))
        if created:
            self.new_product = False               # this step is the new product's warm-up; __call__ must not repeat
        self._step()
        ms = (time.perf_counter() - t0) * 1000.0
        if created:
            self.warmup_ms = ms
            self.log(f"capture    : settle render on a new {self.width}x{self.height} product ({ms:.0f} ms)")
        return ms

    def _step(self) -> None:
        import omni.replicator.core as rep
        rep.orchestrator.step(rt_subframes=self.rt_subframes, pause_timeline=True, delta_time=0.0)

    def _pose(self, request) -> tuple[float, float, float, float, float]:
        """Write the camera's transform and projection; returns (near, far, fov_y_deg, aspect, focal)."""
        from pxr import Gf

        cam = request.camera or {}
        pos = list(cam.get("pos") or (0.0, 0.0, 0.0))
        quat = list(cam.get("quat") or (0.0, 0.0, 0.0, 1.0))
        if len(pos) != 3 or len(quat) != 4:
            raise ValueError(f"capture {request.capture}: bad camera block {cam!r}")
        near = float(cam.get("near", DEFAULT_NEAR))
        far = float(cam.get("far", DEFAULT_FAR))
        aspect = float(cam.get("aspect") or (self.width / max(1, self.height)))
        fov_y = float(cam.get("fov_y_deg") or request.fov or 90.0)

        # vertical fov + aspect -> horizontal fov -> focal length over the fixed horizontal aperture (square pixels)
        tan_x = float(np.tan(np.deg2rad(fov_y) * 0.5)) * aspect
        focal = (H_APERTURE * 0.5) / max(tan_x, 1e-6)
        self.camera.GetFocalLengthAttr().Set(float(focal))
        self.camera.GetHorizontalApertureAttr().Set(float(H_APERTURE))
        self.camera.GetVerticalApertureAttr().Set(float(H_APERTURE / max(aspect, 1e-6)))
        self.camera.GetHorizontalApertureOffsetAttr().Set(0.0)
        self.camera.GetVerticalApertureOffsetAttr().Set(0.0)
        self.camera.GetClippingRangeAttr().Set(Gf.Vec2f(float(near), float(far)))

        rot = Gf.Rotation(Gf.Quatd(float(quat[3]), Gf.Vec3d(float(quat[0]), float(quat[1]), float(quat[2]))))
        matrix = Gf.Matrix4d().SetRotateOnly(rot)
        matrix.SetTranslateOnly(Gf.Vec3d(float(pos[0]), float(pos[1]), float(pos[2])))
        self.xform_attr.Set(matrix)
        return near, far, fov_y, aspect, focal

    @staticmethod
    def _instance_ok(data: dict) -> bool:
        inst = data.get("instance")
        try:
            return isinstance(inst, dict) and np.asarray(inst.get("data")).size > 0
        except Exception:                                          # noqa: BLE001 - missing keys read as empty
            return False

    def _read(self, need_instance: bool = False) -> dict:
        names = ["rgb", "depth", "semantic"]
        if need_instance and self.label_source == "instance" and "instance" in self.annotators:
            names.append("instance")
        data: dict = {}
        per: dict[str, float] = {}
        for name in names:
            t = time.perf_counter()
            data[name] = self.annotators[name].get_data()
            per[name] = round((time.perf_counter() - t) * 1000.0, 2)
        self.last_read_ms = per
        ok = _frame_ok(data) and (not need_instance or self.label_source != "instance" or self._instance_ok(data))
        if not ok:
            for _ in range(2):
                self.log(f"capture    : empty frame; re-stepping {self.width}x{self.height}")
                self._step()
                data, per = {}, {}
                for name in names:
                    t = time.perf_counter()
                    data[name] = self.annotators[name].get_data()
                    per[name] = round((time.perf_counter() - t) * 1000.0, 2)
                self.last_read_ms = per
                if _frame_ok(data) and (not need_instance or self.label_source != "instance" or self._instance_ok(data)):
                    break
        if not _frame_ok(data):
            raise RuntimeError("annotators returned no pixels (rgb, depth or semantic empty)")
        if need_instance and self.label_source == "instance" and not self._instance_ok(data):
            raise RuntimeError("instance_id_segmentation returned no pixels")
        return data

    # ---------------------------------------------------------------- conversions
    def _class_plane(self, semantic, depth: np.ndarray, depth_max: float) -> np.ndarray:
        """Replicator semantic ids -> the protocol's class ids by label name (per-frame id table)."""
        ids = np.asarray(semantic["data"]).reshape(self.height, self.width)
        info = semantic.get("info") or {}
        labels = info.get("idToLabels") or {}
        max_id = max([int(k) for k in labels] or [0])
        lut = np.zeros(max_id + 2, np.uint8)
        background = np.zeros(max_id + 2, bool)
        for key, value in labels.items():
            ident = int(key)
            name = value.get("class", "") if isinstance(value, dict) else str(value)
            name = name.split(",")[0].strip()          # nested labels may be merged as "a,b"
            if name == "BACKGROUND":
                background[ident] = True
                lut[ident] = self.sky_id
            elif name == "UNLABELLED" or not name:
                lut[ident] = self.unlabelled_id
            else:
                lut[ident] = np.uint8(self.by_name.get(name, 0))
        cls = lut[np.minimum(ids, len(lut) - 1)]
        # sky is the background with no geometry behind it (protocol section 6); background over geometry is unlabelled
        has_geometry = np.isfinite(depth) & (depth < depth_max)
        cls[background[np.minimum(ids, len(lut) - 1)] & has_geometry] = self.unlabelled_id
        return cls

    # ---------------------------------------------------------------- the handler
    def __call__(self, request) -> CaptureReply:
        t_capture = time.perf_counter()
        outs = [str(o) for o in request.outputs]
        unsupported = [o for o in outs if o not in SERVED]
        if unsupported:
            return CaptureReply(protocol.error_result_params(
                request.capture, "unsupported_output",
                f"this renderer serves {', '.join(SERVED)}; asked for {', '.join(unsupported)}", frame=request.frame), [])
        self._validate_size(int(request.width), int(request.height), f"capture {request.capture}")

        need_instance = "instance" in outs or "labels" in outs
        self._ensure_product(int(request.width), int(request.height))
        if need_instance and self.label_source == "instance":
            self._ensure_instance_annotator()
        first = self.new_product
        if first:
            t0 = time.perf_counter()
            self._step()
            self.warmup_ms = (time.perf_counter() - t0) * 1000.0
            self.new_product = False
            self.log(f"capture    : warm-up step {self.warmup_ms:.0f} ms on a new product")

        near, far, fov_y, aspect, focal = self._pose(request)
        t_apply = time.perf_counter()
        # One re-render retry: Kit's semantic label table occasionally fails an internal lookup on a single frame
        # (measured: 4 of 200 frames, IndexError) and the same frame renders clean on the next step. A failed
        # capture means the core gets no sensor data for that tick, so retrying here is what keeps the frame
        # contract (an error after three identical failures still propagates).
        last_exc = None
        for attempt in range(3):
            t_step0 = time.perf_counter()
            self._step()
            step_ms = (time.perf_counter() - t_step0) * 1000.0
            t_read0 = time.perf_counter()
            try:
                data = self._read(need_instance=need_instance)
                read_ms = (time.perf_counter() - t_read0) * 1000.0
                t_conv0 = time.perf_counter()
                rgb = np.ascontiguousarray(np.asarray(data["rgb"]))
                if rgb.shape[:2] != (self.height, self.width) or rgb.shape[2] < 4:
                    raise ValueError(f"capture {request.capture}: rgb shape {rgb.shape}, "
                                     f"want ({self.height}, {self.width}, 4)")
                rgba = np.empty_like(rgb, dtype=np.uint8)
                rgba[...] = rgb
                rgba[..., 3] = 255
                raw_depth = np.asarray(data["depth"], dtype=np.float32).reshape(self.height, self.width)
                depth_max = float(far)
                cls = self._class_plane(data["semantic"], raw_depth, depth_max)
                depth_out = raw_depth
                depth_stale = False
                if self.stale_depth_debug:
                    prev, self._prev_depth = self._prev_depth, raw_depth.copy()
                    if prev is not None and prev.shape == raw_depth.shape:
                        depth_out = prev
                        depth_stale = True
                instance_ids = None
                labels = None
                instance_ms = labels_ms = 0.0
                if need_instance:
                    t_inst0 = time.perf_counter()
                    if self.label_source == "instance":
                        inst = data.get("instance") or {}
                        instance_ids, _ = self.labels.instance_ids(
                            inst.get("data"), inst.get("info") or {}, self.width, self.height)
                    else:
                        sem = data.get("semantic") or {}
                        instance_ids, _ = self.labels.instance_ids_from_semantic(
                            sem.get("data"), sem.get("info") or {}, self.width, self.height)
                    instance_ms = (time.perf_counter() - t_inst0) * 1000.0
                    if "labels" in outs:
                        t_lab0 = time.perf_counter()
                        labels = self.labels.labels_block(request, instance_ids, self.width, self.height)
                        labels_ms = (time.perf_counter() - t_lab0) * 1000.0
                convert_ms = (time.perf_counter() - t_conv0) * 1000.0
            except Exception as exc:                          # noqa: BLE001 - retry the render, then propagate
                last_exc = exc
                self.log(f"capture    : {request.capture} frame {request.frame} failed ({exc!r}); "
                         f"re-stepping ({attempt + 1}/3)")
                continue
            break
        else:
            raise last_exc
        planes = {"rgb": protocol.rgba8(rgba), "semantic": protocol.class_u8(cls)}
        if "depth" in outs:                       # the core's ground fill or a depth sensor asked for it
            planes["depth"] = protocol.depth_f32(np.where(np.isfinite(depth_out) & (depth_out < depth_max), depth_out,
                                                          np.float32(depth_max)).astype("<f4"))
        if "instance" in outs:
            if instance_ids is None:
                raise RuntimeError("instance output requested without an instance plane")
            planes["instance"] = protocol.instance_rgba8_from_ids(instance_ids, shape=(self.height, self.width))
        msg = {
            "step_ms": round(step_ms, 1), "read_ms": round(read_ms, 1), "convert_ms": round(convert_ms, 1),
            "subframes": self.rt_subframes, "first": bool(first),
            "fov_y_deg": round(fov_y, 3), "aspect": round(aspect, 4), "focal_mm": round(focal, 4),
            "near": near, "far": far,
        }
        msg["read_ms_by"] = dict(getattr(self, "last_read_ms", {}))
        if need_instance:
            msg["instance_ms"] = round(instance_ms, 2)
            msg["labels_ms"] = round(labels_ms, 2)
            msg["instance_px"] = int(self.labels.last_stats.get("instance_px", 0))
            if self.labels.last_stats.get("unmapped_uid_px"):
                msg["instance_unknown_px"] = int(self.labels.last_stats["unmapped_uid_px"])
        if self.stale_depth_debug:
            msg["depth_stale"] = depth_stale
        params, blobs = protocol.build_result(request, planes, labels=labels, depth_max=depth_max, timing=msg)
        elapsed = (time.perf_counter() - t_capture) * 1000.0
        self.captures += 1
        if first or self.first_capture_ms is None:
            self.first_capture_ms = elapsed
            self.log(f"capture    : FIRST {request.capture} frame={request.frame} {self.width}x{self.height} "
                     f"{elapsed:.0f} ms (step {step_ms:.0f}, read {read_ms:.0f}, convert {convert_ms:.0f})")
        elif self.captures % 20 == 0:
            self.log(f"capture    : {request.capture} frame={request.frame} {elapsed:.0f} ms "
                     f"(step {step_ms:.0f}, read {read_ms:.0f}, convert {convert_ms:.0f})")
        return CaptureReply(params, blobs)
