from __future__ import annotations

import math

import pytest

from portal import buffers
from worker.postproc import PostProcessor
from worker.state import CamState, FrameMeta, StateBuffer, SIM_PAUSED


def test_postproc_frames_and_epoch_validity(shm_root, sample_world, sample_vehicle):
    path = str(shm_root / "sem" / "state.bin")
    buf = StateBuffer.create(path, 16, 12, free_w=8, free_h=6)
    pp = PostProcessor(path, sample_world, sample_vehicle)
    raw_pix = bytes((10, 20, 30, 255)) * (16 * 12)
    buf.raw.write(FrameMeta(epoch=0, seq=0, capture_ns=100, valid=1,
                            pose_x=0.5, pose_y=2.0, pose_yaw=0.0), raw_pix)
    assert pp.step_once(buf) is True
    frame = buf.processed.read()
    assert frame.meta.valid == 1 and frame.meta.seq == 0 and frame.meta.capture_ns == 100
    assert frame.pixels[:3] == bytes([30, 20, 10])
    assert pp.step_once(buf) is False
    buf.raw.invalidate(1)
    assert pp.step_once(buf) is True
    proc = buf.processed.read()
    assert proc.meta.valid == 0 and proc.meta.epoch == 1 and proc.meta.seq == 0
    assert pp.step_once(buf) is False
    buf.raw.write(FrameMeta(epoch=1, seq=0, capture_ns=0, valid=1), raw_pix)
    assert pp.step_once(buf) is True
    proc = buf.processed.read()
    assert proc.meta.valid == 1 and proc.meta.epoch == 1 and proc.meta.seq == 0
    buf.raw.write(FrameMeta(epoch=2, seq=0, capture_ns=0, valid=1), raw_pix)
    pp.step_once(buf)
    assert buf.processed.read().meta.epoch == 2
    buf.close()


def test_input_camera_and_reset_semantics(shm_root):
    path = str(shm_root / "sem2" / "state.bin")
    with StateBuffer.create(path, 8, 6, free_w=4, free_h=3) as buf:
        assert buffers.apply_input(buf, servo_deg=1.0, left_mps=0.5, right_mps=0.25)
        inp = buf.read_input()
        assert (inp.servo_deg, inp.left_mps, inp.right_mps) == pytest.approx((1.0, 0.5, 0.25))
        assert buffers.apply_input(buf, left_mps=-0.5)
        inp = buf.read_input()
        assert (inp.servo_deg, inp.left_mps, inp.right_mps) == pytest.approx((1.0, -0.5, 0.25))
        assert not buffers.apply_input(buf, servo_deg=float("nan"))
        assert buf.read_input().servo_deg == pytest.approx(1.0)
        buffers.apply_pause(buf, True)
        assert buf.desired_paused() == 1
        buf.set_sim_state(SIM_PAUSED)
        from worker.state import FMT_JPEG, FMT_RGB888, MODE_COLOR
        buf.fb.write(FrameMeta(epoch=0, seq=1, width=8, height=6,
                               format=FMT_JPEG, valid=1, mode=0, quality=80),
                     b"\xff\xd8abc\xff\xd9")
        buf.user.write(FrameMeta(epoch=0, seq=1, width=8, height=6,
                                 format=FMT_JPEG, valid=1, mode=0, quality=80),
                       b"\xff\xd8xyz\xff\xd9")
        epoch = buf.reset_epoch()
        buffers.apply_reset(buf)
        assert buf.reset_epoch() == epoch + 1
        inp = buf.read_input()
        assert inp.servo_deg == 0.0 and inp.left_mps == 0.0 and inp.right_mps == 0.0
        assert buf.desired_paused() == 1 and buf.sim_state() == SIM_PAUSED
        # Reset clears FB and lower-controller debug slots immediately.
        assert buf.fb.read().meta.valid == 0 and buf.user.read().meta.valid == 0
        buffers.apply_pause(buf, False)
        assert buf.desired_paused() == 0
        assert buf.sim_state() == SIM_PAUSED


def test_view_op_math(shm_root):
    path = str(shm_root / "sem3" / "state.bin")
    with StateBuffer.create(path, 8, 6, free_w=4, free_h=3) as buf:
        initial = CamState(target_x=3.0, target_y=2.0, target_z=0.0, distance=6.0,
                           azimuth=math.radians(45), elevation=math.radians(35))
        buf.write_cam(initial)
        st = buffers.apply_view(buf, "orbit", dx=100.0, dy=40.0)
        assert st.azimuth == pytest.approx(initial.azimuth - 0.5)
        assert st.elevation == pytest.approx(initial.elevation + 0.2)
        st2 = buffers.apply_view(buf, "orbit", dx=0, dy=100000.0)
        assert st2.elevation == pytest.approx(math.radians(85))
        st3 = buffers.apply_view(buf, "zoom", dz=10000.0)
        assert st3.distance == pytest.approx(50.0)
        st4 = buffers.apply_view(buf, "zoom", dz=-100000.0)
        assert st4.distance == pytest.approx(0.3)
        before = buf.read_cam()
        st5 = buffers.apply_view(buf, "pan", dx=100.0, dy=0.0)
        assert st5.target_x != before.target_x or st5.target_y != before.target_y
        saved = buf.read_cam()
        assert (saved.target_x, saved.target_y, saved.target_z) == pytest.approx(
            (st5.target_x, st5.target_y, st5.target_z))
        with pytest.raises(ValueError):
            buffers.apply_view_op(saved, "bogus")
