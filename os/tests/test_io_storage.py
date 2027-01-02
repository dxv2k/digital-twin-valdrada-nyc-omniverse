"""Storage manager: versions and rollback, region and time retrieval, reservation history, mounts and shares."""
import base64

from spatialos.kernel.errno import EACCES, EBUSY, ENOENT, EPERM
from sos import Query, SpatialOS
from sos.managers.storage import StorageManager
from sos.run import load_os_config
from sos.sdk import Client, InProcess

ZONE = [100.0, 100.0, 0.0, 200.0, 200.0, 120.0]


def run(store, op, now=0, by=0, **args):
    """`by`: the vendor that calls; 0 is the operator."""
    return store.execute(Query("storage", op, args, agent=1, vendor=by), now)


def test_versions_are_kept_to_twenty_and_rollback_adds_one_with_the_old_content():
    store = StorageManager()
    for i in range(1, 26):
        assert run(store, "write", name="map", data={"i": i}, now=i).result["version"] == i
    assert run(store, "retrieve", name="map", version=5).status == -ENOENT
    assert run(store, "retrieve", name="map", version=6).result["data"] == {"i": 6}
    assert run(store, "retrieve", name="map", time=10).result["data"] == {"i": 10}
    assert run(store, "rollback", name="map", version=7).result["version"] == 26
    assert run(store, "retrieve", name="map").result["data"] == {"i": 7}


def test_rollback_of_a_zone_is_refused_while_space_in_it_is_reserved():
    store = StorageManager()
    run(store, "write", name="z", type="zone", data="old", region=ZONE)
    run(store, "write", name="z", type="zone", data="new", region=[500, 500, 0, 600, 600, 120])
    run(store, "record", rid=9, volumes=[[6, 6, 4, 50, 60]])     # a cell inside the old zone
    r = run(store, "rollback", name="z", version=1, now=10)
    assert r.status == -EBUSY and r.result == {"rids": [9]}
    assert run(store, "retrieve", name="z").result["data"] == "new"
    assert run(store, "rollback", name="z", version=1, now=60).status == 0   # the reservation is over


def test_region_and_time_select_events_reservations_and_items():
    store = StorageManager()
    run(store, "log", rows=[{"t": 5, "kind": "near", "region": [10, 10, 10, 10, 10, 10], "detail": {"a": 1}},
                            {"t": 5, "kind": "far", "region": [900, 900, 10, 900, 900, 10]},
                            {"t": 50, "kind": "late", "region": [10, 10, 10, 10, 10, 10]},
                            {"t": 5, "kind": "nowhere"}])
    run(store, "record", rid=1, boxes=[[0, 0, 0, 20, 20, 10, 0, 10]])
    run(store, "record", rid=2, boxes=[[0, 0, 0, 20, 20, 10, 30, 40]])
    run(store, "write", name="z", type="zone", data=1, region=ZONE)
    r = run(store, "retrieve", region=[0, 0, 0, 20, 20, 20], t0=0, t1=10).result
    assert [e["kind"] for e in r["events"]] == ["near"] and r["events"][0]["detail"] == {"a": 1}
    assert [x["rid"] for x in r["reservations"]] == [1] and r["items"] == []
    assert [e["kind"] for e in run(store, "retrieve", t0=0, t1=10).result["events"]] == ["near", "far", "nowhere"]


def test_release_keeps_what_was_held_and_drops_the_rest():
    store = StorageManager()
    run(store, "record", rid=1, volumes=[[0, 0, 0, 10, 20], [1, 0, 0, 20, 30]])
    run(store, "record", rid=1, from_step=15)
    r = run(store, "retrieve", types=["reservations"]).result["reservations"]
    assert [(x["t0"], x["t1"]) for x in r] == [(10, 15)]


def test_a_vendor_sees_its_own_and_what_is_shared():
    store = StorageManager()
    assert run(store, "write", name="obs", data=1, by=1).status == -EPERM      # not mounted
    run(store, "mount", by=1)
    run(store, "mount", by=2)
    assert run(store, "write", name="obs", data=1, by=1).status == 0
    assert run(store, "retrieve", name="obs", by=2).status == -EACCES
    assert run(store, "write", name="obs", data=2, by=2).status == -EACCES
    assert run(store, "share", name="obs", vendor=2).status == 0   # by the operator
    assert run(store, "retrieve", name="obs", by=2).result["data"] == 1
    run(store, "record", rid=4, boxes=[[0, 0, 0, 1, 1, 1, 0, 5]], by=1)
    assert run(store, "retrieve", types=["reservations"], by=2).result["reservations"] == []
    run(store, "share", rid=4, vendor=2, by=1)
    assert [x["rid"] for x in run(store, "retrieve", types=["reservations"], by=2).result["reservations"]] == [4]


def test_delete_forgets_an_item_and_old_history():
    store = StorageManager()
    run(store, "mount", by=1)
    run(store, "write", name="page", data=1, by=1, region=ZONE)
    run(store, "share", name="page", vendor=2, by=1)
    assert run(store, "delete", name="page", by=2).status == -EACCES
    assert run(store, "delete", name="page", by=1).status == 0
    assert run(store, "delete", name="page").status == -ENOENT
    assert run(store, "retrieve", region=ZONE).result["items"] == []
    run(store, "mount", by=2)
    run(store, "write", name="page", data=2, by=1)
    assert run(store, "retrieve", name="page", by=2).status == -EACCES       # the share went with the item

    run(store, "log", rows=[{"t": t, "kind": "e", "region": [1, 1, 1, 1, 1, 1]} for t in (9, 10)])
    run(store, "record", rid=1, boxes=[[0, 0, 0, 1, 1, 1, 0, 10]])
    run(store, "record", rid=2, boxes=[[0, 0, 0, 1, 1, 1, 5, 11]])
    assert run(store, "delete", before=10, by=1).status == -EPERM
    assert run(store, "delete", before=10).result == {"events": 1, "reservations": 1}
    left = run(store, "retrieve", region=[0, 0, 0, 2, 2, 2]).result
    assert [e["t"] for e in left["events"]] == [10] and [r["rid"] for r in left["reservations"]] == [2]


def test_a_checkpoint_survives_reopening_and_comes_through_the_system_call(tmp_path):
    os = SpatialOS(load_os_config("s_small"))
    store = StorageManager(tmp_path / "s.db")
    os.mount("storage", store)
    client = Client(InProcess(os))
    client.connect()
    client.submit(Query("storage", "mount", {}))
    call = client.submit(Query("storage", "checkpoint", {"name": "twin", "data_b64": base64.b64encode(b"\0\1").decode()}))
    os.step()
    assert client.poll(call).result == {"name": "twin", "version": 1}
    store.close()
    r = run(StorageManager(tmp_path / "s.db"), "retrieve", name="twin")
    assert base64.b64decode(r.result["data_b64"]) == b"\0\1"


def test_a_vendor_cannot_add_to_the_history_of_another():
    store = StorageManager()
    run(store, "record", rid=4, boxes=[[0, 0, 0, 1, 1, 1, 0, 5]], by=1)
    assert run(store, "record", rid=4, boxes=[[5, 5, 0, 6, 6, 1, 0, 5]], by=2).status == -EACCES
    assert run(store, "record", rid=4, from_step=1, by=2).status == -EACCES
    assert run(store, "log", rows=[{"kind": "forged", "claim": 4}], by=2).status == -EACCES
    assert run(store, "record", rid=4, boxes=[[2, 2, 0, 3, 3, 1, 0, 5]]).status == 0      # the operator
    rows = run(store, "retrieve", types=["reservations"], by=1).result["reservations"]
    assert [(r["vendor"], r["t1"]) for r in rows] == [(1, 5), (1, 5)]
