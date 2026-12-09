from corparius.app import practice
from corparius.store import Store


def test_practice_checkpoints_are_isolated_and_resume_after_reopen(tmp_path):
    with Store(str(tmp_path)) as store:
        store.save_state("real-company", {"tick": 12})
        assert practice.view(store) == {"version": 0, "stage": "welcome"}
        assert practice.advance(store, "approve", 0) is None
        assert practice.advance(store, "create", 0) == {"version": 1, "stage": "ready"}
        assert practice.advance(store, "run", 1) == {"version": 2, "stage": "review"}

    with Store(str(tmp_path)) as store:
        assert practice.view(store) == {"version": 2, "stage": "review"}
        assert practice.advance(store, "reject", 2) == {"version": 3, "stage": "rejected"}
        assert practice.advance(store, "approve", 2) is None
        assert practice.advance(store, "restart", 3) == {"version": 4, "stage": "ready"}
        assert practice.advance(store, "run", 4) == {"version": 5, "stage": "review"}
        assert practice.advance(store, "approve", 5) == {"version": 6, "stage": "approved"}
        assert store.load_state("real-company") == {"tick": 12}
        assert store.list_jobs() == []
        assert store.list_approvals("real-company") == []


def test_checkpoint_compare_and_swap_rejects_another_clients_old_state(tmp_path):
    with Store(str(tmp_path)) as first, Store(str(tmp_path)) as second:
        assert first.replace_state("slot", {}, {"version": 1})
        assert not second.replace_state("slot", {}, {"version": 1})
        expected = second.load_state("slot")
        assert first.replace_state("slot", expected, {"version": 2})
        assert not second.replace_state("slot", expected, {"version": 3})
