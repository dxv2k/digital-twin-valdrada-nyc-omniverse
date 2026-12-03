"""Render the semantic segmentation of the current camera with Replicator and save it (run through the live command channel).

    cp tools/usd/omniverse/semantic_mask.py /tmp/valdrada-kit/cmd.py

Writes <OUT>_rgb.png, <OUT>_mask.png (class colours) and <OUT>_labels.txt (id -> class), proving the labels written by
tools/usd/label_semantics.py are seen by Replicator. Edit CAMERA and OUT below.
"""
import omni.replicator.core as rep
import omni.usd
from omni.kit.viewport.utility import get_active_viewport

CAMERA = "/Cam"
OUT = "/tmp/valdrada-kit/semantic"
RES = (1280, 720)


async def run():
    from PIL import Image
    import numpy as np

    app = omni.kit.app.get_app()
    for _ in range(60):
        await app.next_update_async()
    rp = rep.create.render_product(CAMERA, RES)
    seg = rep.AnnotatorRegistry.get_annotator("semantic_segmentation", init_params={"colorize": True, "semanticTypes": ["class"]})
    rgb = rep.AnnotatorRegistry.get_annotator("rgb")
    seg.attach(rp)
    rgb.attach(rp)
    for _ in range(10):  # the first steps can return empty buffers while the render product warms up
        await rep.orchestrator.step_async()
        d = seg.get_data()
        if np.asarray(d["data"]).ndim == 3 and np.asarray(d["data"]).shape[0] > 1:
            break
    mask, color = np.asarray(d["data"]), np.asarray(rgb.get_data())
    open(OUT + "_shapes.txt", "w").write("mask %s rgb %s\n" % (mask.shape, color.shape))
    Image.fromarray(np.ascontiguousarray(mask[..., :3]).astype("uint8")).save(OUT + "_mask.png")
    Image.fromarray(np.ascontiguousarray(color[..., :3]).astype("uint8")).save(OUT + "_rgb.png")
    open(OUT + "_labels.txt", "w").write(str(d["info"]["idToLabels"]) + "\n")
    seg.detach()
    rgb.detach()
