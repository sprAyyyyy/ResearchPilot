import sys
from importlib.util import find_spec

import pytest

from researchpilot.application import epoch

REVISION = "a" * 40

pytestmark = pytest.mark.skipif(find_spec("mcp") is None, reason="requires the operator application")

def test_operator_cli_rejects_legacy_flags_and_unapproved_provisioning(tmp_path, monkeypatch, capsys):
    from researchpilot.application import live

    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    journal = private / "epoch.sqlite3"
    monkeypatch.setattr(epoch, "PRODUCTION_JOURNAL", journal)
    monkeypatch.setattr(live, "_verify_revision", lambda: REVISION)
    monkeypatch.setenv("RESEARCHPILOT_PROSPECTIVE_PROVISION_APPROVED", "true")
    monkeypatch.setattr(sys, "argv", ["live", "--provision-epoch"])
    with pytest.raises(SystemExit, match="1"):
        live.main()
    assert "epoch_provisioning_approval_required" in capsys.readouterr().err
    assert not journal.exists()
    monkeypatch.setenv("RESEARCHPILOT_EPOCH_PROVISION_APPROVED", "true")
    live.main()
    monkeypatch.setenv("RESEARCHPILOT_LIVE_APPROVED", "true")
    monkeypatch.setenv("RESEARCHPILOT_EXPERIMENT_A2_GENERATION_APPROVED", "true")
    monkeypatch.setenv("RESEARCHPILOT_EXPERIMENT_A2_APPROVED_QUESTION", epoch.EPOCH_SLOTS["A2"])
    monkeypatch.setattr(sys, "argv", ["live", "--run-epoch", "A2", "--question", epoch.EPOCH_SLOTS["A2"]])
    with pytest.raises(SystemExit, match="1"):
        live.main()
    assert "generation_approval_required" in capsys.readouterr().err
    assert epoch.epoch_status(journal)["admissions"] == []
