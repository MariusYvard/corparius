from corparius.app import evaluation
from corparius.config.settings import Settings
from corparius.store import Store


def test_workflow_evaluation_uses_the_corpus_threshold_and_persists_receipt(tmp_path):
    with Store(str(tmp_path)) as store:
        report = evaluation.run(store, Settings(), "workflow-fixture")
        assert report["status"] == "passed"
        assert len(report["corpus_sha256"]) == 64
        assert report["minimum_passed"] == 4
        assert len(report["checks"]) == 4
        assert all(check["passed"] for check in report["checks"])
        assert evaluation.recent(store)[0]["id"] == report["id"]
        assert store.list_jobs(kind="business_workflow") == []
