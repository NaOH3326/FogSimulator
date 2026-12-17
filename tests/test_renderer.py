from __future__ import annotations

from worker import session as worker_session


def test_select_renderer_modes(monkeypatch):
    monkeypatch.setattr(worker_session.shutil, "which", lambda name: None)
    monkeypatch.setattr(worker_session, "_gpu_render_nodes", lambda: [])
    label, prefix, note = worker_session.select_renderer({"FOGSIM_RENDERER": "auto"})
    assert label == "software" and prefix == [] and "fallback" in note
    label, prefix, _ = worker_session.select_renderer({"FOGSIM_RENDERER": "hardware"})
    assert label == "software" and prefix == []

    monkeypatch.setattr(worker_session.shutil, "which", lambda name: "/usr/bin/vglrun")
    monkeypatch.setattr(worker_session, "_gpu_render_nodes",
                        lambda: ["/dev/dri/renderD128"])
    label, prefix, note = worker_session.select_renderer({"FOGSIM_RENDERER": "auto"})
    assert label == "hardware" and prefix == ["/usr/bin/vglrun", "-d", "egl"]
    assert "renderD128" in note
    label, prefix, _ = worker_session.select_renderer({"FOGSIM_RENDERER": "software"})
    assert label == "software" and prefix == []
    label, prefix, _ = worker_session.select_renderer({"FOGSIM_RENDERER": "hardware"})
    assert label == "hardware"

    monkeypatch.setattr(worker_session.shutil, "which", lambda name: "/usr/bin/vglrun")
    monkeypatch.setattr(worker_session, "_gpu_render_nodes", lambda: [])
    label, prefix, note = worker_session.select_renderer({"FOGSIM_RENDERER": "hardware"})
    assert label == "software" and prefix == [] and "fallback" in note
