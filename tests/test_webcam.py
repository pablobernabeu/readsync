"""Tests for the webcam strand.

The camera and the gaze model are behind protocols, so the tracker's own logic is
tested with scripted stand-ins and needs no hardware. The calibration fit and the
angular-error helpers are pure maths and are checked against known values.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import readsync.webcam.tracker as tracker_module
from readsync.security import new_data_key
from readsync.session import HeadlessPresenter, ReadingSession
from readsync.storage import EventLog
from readsync.text import Passage
from readsync.webcam import (
    FACE_LANDMARKER_SHA256,
    FACE_LANDMARKER_URL,
    AffineCalibration,
    GazeSignals,
    HeadAwareGazeModel,
    MediaPipeIrisEstimator,
    PolynomialCalibration,
    WebcamTracker,
    aggregate_signals,
    angular_error,
    average_feature,
    cross_validated_error,
    fit_from_fixations,
    fit_head_aware,
    fit_polynomial_from_fixations,
    head_pose_from_matrix,
    mean_angular_error,
    median_feature,
    pixels_to_degrees,
)

_ROOT = Path(__file__).resolve().parent.parent


class ScriptedCamera:
    """A frame source that yields a sentinel frame a fixed number of times."""

    def __init__(self, frames: int = 1000) -> None:
        self._left = frames
        self.closed = False

    def read(self) -> object | None:
        if self._left <= 0:
            return None
        self._left -= 1
        return object()

    def close(self) -> None:
        self.closed = True


class ScriptedEstimator:
    """A gaze estimator that returns a fixed normalised point and confidence."""

    def __init__(self, point: tuple[float, float, float] | None) -> None:
        self.point = point
        self.calibrated = False

    def estimate(self, frame: object) -> tuple[float, float, float] | None:
        return self.point

    def calibrate(self) -> None:
        self.calibrated = True


def _running_tracker(estimator: ScriptedEstimator, **kwargs: object) -> WebcamTracker:
    tracker = WebcamTracker(
        estimator=estimator,
        camera=ScriptedCamera(),
        screen_size=(1000, 800),
        **kwargs,  # type: ignore[arg-type]
    )
    tracker.connect()
    tracker.start_recording()
    return tracker


def test_poll_is_silent_until_recording() -> None:
    tracker = WebcamTracker(estimator=ScriptedEstimator((0.5, 0.5, 1.0)), camera=ScriptedCamera())
    assert tracker.poll(0.0) is None


def test_poll_scales_normalised_gaze_to_pixels() -> None:
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.25, 0.9)))
    sample = tracker.poll(0.0)
    assert sample is not None
    assert sample.x == pytest.approx(0.5 * 999)
    assert sample.y == pytest.approx(0.25 * 799)
    assert sample.valid


def test_low_confidence_is_marked_invalid() -> None:
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 0.2)), min_confidence=0.5)
    sample = tracker.poll(0.0)
    assert sample is not None and not sample.valid


def test_no_gaze_yields_an_invalid_sample() -> None:
    tracker = _running_tracker(ScriptedEstimator(None))
    sample = tracker.poll(0.0)
    assert sample is not None and not sample.valid


def test_emission_is_throttled_to_the_max_rate() -> None:
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=10.0)
    assert tracker.poll(0.0) is not None  # first sample emits
    assert tracker.poll(0.05) is None  # 0.05 s later is inside the 0.1 s interval
    assert tracker.poll(0.10) is not None  # a full interval on, it emits again


def test_frame_jitter_does_not_lower_the_rate() -> None:
    # A 60 Hz display with frame times up to 1 ms early or late, polled for one
    # second at a 30 Hz cap. Every second frame should give a sample, including
    # those that arrive early.
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=30.0)
    jitter = [0.0, 0.001, -0.001, 0.0005, -0.0008, 0.001]
    times = [i / 60 + jitter[i % len(jitter)] for i in range(60)]
    emitted = [i for i, t in enumerate(times) if tracker.poll(t) is not None]
    assert emitted == list(range(0, 60, 2))


def test_alternating_jitter_near_the_cap_keeps_the_rate() -> None:
    # Display periods at or just above the interval, with frames alternately
    # late and early, once locked the tracker at half the display rate.
    for rate_hz, jitter in ((59.94, (0.002, -0.003)), (75.0, (-0.0014, 0.0014))):
        tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=60.0)
        n = int(10 * rate_hz)
        times = [i / rate_hz + jitter[i % 2] for i in range(n)]
        emitted = sum(tracker.poll(t) is not None for t in times)
        assert emitted >= 10 * min(rate_hz, 60.0) - 10


def test_a_cap_at_the_display_rate_takes_every_frame() -> None:
    # A 60 Hz display with frame times up to 2 ms early or late and a 60 Hz cap.
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=60.0)
    jitter = [0.0, 0.002, -0.002, 0.0015, -0.0018, 0.002, -0.002]
    times = [i / 60 + jitter[i % len(jitter)] for i in range(120)]
    assert all(tracker.poll(t) is not None for t in times)


def test_the_rate_cap_holds_on_a_fast_display() -> None:
    # A 144 Hz display polled for two seconds at a 30 Hz cap.
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=30.0)
    emitted = [i for i in range(288) if tracker.poll(i / 144) is not None]
    assert 59 <= len(emitted) <= 61


def test_the_rate_cap_cannot_be_changed_after_construction() -> None:
    # poll() keeps the interval set at construction, so describe() would record a
    # changed cap that was never applied.
    tracker = WebcamTracker(estimator=ScriptedEstimator(None), max_rate_hz=30.0)
    with pytest.raises(AttributeError):
        tracker.max_rate_hz = 60.0  # type: ignore[misc]
    assert tracker.describe()["max_rate_hz"] == 30.0


def test_a_slightly_early_poll_counts_as_on_time() -> None:
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=10.0)
    assert tracker.poll(0.0) is not None
    assert tracker.poll(0.095) is not None  # due at 0.1


def test_a_late_sample_is_not_followed_at_once() -> None:
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=10.0)
    assert tracker.poll(0.0) is not None
    assert tracker.poll(0.195) is not None  # due at 0.1, taken late
    assert tracker.poll(0.2) is None  # less than a quarter of an interval after it
    assert tracker.poll(0.3) is not None


def test_repeated_or_earlier_poll_times_are_ignored() -> None:
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=10.0)
    assert tracker.poll(0.0) is not None
    assert tracker.poll(0.4) is not None
    assert tracker.poll(0.4) is None
    assert tracker.poll(0.39) is None


def test_the_schedule_restarts_after_a_long_gap() -> None:
    tracker = _running_tracker(ScriptedEstimator((0.5, 0.5, 1.0)), max_rate_hz=10.0)
    assert tracker.poll(0.0) is not None
    assert tracker.poll(1.0) is not None  # a poll after a gap of 1 s
    assert tracker.poll(1.05) is None  # the next sample is due at 1.1
    assert tracker.poll(1.1) is not None


class SilentCamera(ScriptedCamera):
    """A frame source that never gives a frame, like an absent or busy camera."""

    def read(self) -> object | None:
        return None


class WarmingCamera(ScriptedCamera):
    """A frame source that gives no frames until it has warmed up."""

    def __init__(self, warm_up: float) -> None:
        super().__init__()
        self._ready_at = time.monotonic() + warm_up

    def read(self) -> object | None:
        return None if time.monotonic() < self._ready_at else super().read()


class PreparedEstimator(ScriptedEstimator):
    """A scripted estimator that counts calls to its optional ``prepare``."""

    def __init__(self, error: Exception | None = None) -> None:
        super().__init__((0.5, 0.5, 1.0))
        self.error = error
        self.prepared = 0

    def prepare(self) -> None:
        self.prepared += 1
        if self.error is not None:
            raise self.error


def test_connect_says_what_to_check_when_the_camera_gives_no_frame() -> None:
    tracker = WebcamTracker(
        estimator=ScriptedEstimator(None), camera=SilentCamera(), frame_timeout=0.05
    )
    with pytest.raises(RuntimeError, match="no frame within 0.05 s") as raised:
        tracker.connect()
    # A session run with frame_timeout=None completes with no gaze, so the
    # message names the causes to check and does not offer that way round them.
    message = str(raised.value)
    assert "connected" in message
    assert "permission" in message
    assert "frame_timeout" not in message


def test_connect_waits_frame_timeout_seconds_for_a_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    # A clock that moves only while connect() sleeps, so the wait is measured exactly.
    fake_time = SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
    monkeypatch.setattr(tracker_module, "time", fake_time)
    tracker = WebcamTracker(
        estimator=ScriptedEstimator(None), camera=SilentCamera(), frame_timeout=2.0
    )
    with pytest.raises(RuntimeError, match="no frame within 2 s"):
        tracker.connect()
    assert clock[0] - 100.0 == pytest.approx(2.0, abs=0.011)


def test_connect_waits_for_a_camera_that_is_warming_up() -> None:
    tracker = WebcamTracker(
        estimator=ScriptedEstimator(None), camera=WarmingCamera(0.05), frame_timeout=1.0
    )
    tracker.connect()


def test_connect_without_a_frame_timeout_needs_no_frame() -> None:
    tracker = WebcamTracker(
        estimator=ScriptedEstimator(None), camera=SilentCamera(), frame_timeout=None
    )
    tracker.connect()


@pytest.mark.parametrize("timeout", [0.0, -1.0, math.nan])
def test_a_frame_timeout_must_be_positive(timeout: float) -> None:
    with pytest.raises(ValueError, match="frame_timeout"):
        WebcamTracker(estimator=ScriptedEstimator(None), frame_timeout=timeout)


def test_connect_prepares_the_estimator_once() -> None:
    estimator = PreparedEstimator()
    WebcamTracker(estimator=estimator, camera=ScriptedCamera()).connect()
    assert estimator.prepared == 1


def test_connect_passes_on_an_error_from_preparing_the_estimator() -> None:
    estimator = PreparedEstimator(RuntimeError("FaceLandmarker model not found"))
    tracker = WebcamTracker(estimator=estimator, camera=ScriptedCamera())
    with pytest.raises(RuntimeError, match="model not found"):
        tracker.connect()


def test_connect_prepares_the_estimator_before_waiting_for_the_camera() -> None:
    estimator = PreparedEstimator(RuntimeError("FaceLandmarker model not found"))
    tracker = WebcamTracker(estimator=estimator, camera=SilentCamera(), frame_timeout=0.05)
    with pytest.raises(RuntimeError, match="model not found"):
        tracker.connect()


def test_a_session_without_camera_frames_stops_before_writing_a_record(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    session = ReadingSession(
        participant="p-anon-01",
        tracker=WebcamTracker(
            estimator=ScriptedEstimator((0.5, 0.5, 1.0)),
            camera=SilentCamera(),
            frame_timeout=0.05,
        ),
        presenter=HeadlessPresenter(seconds_per_passage=0.2),
        log=log,
    )
    with pytest.raises(RuntimeError, match="no frame"):
        session.run([Passage(id="p1", text="the cat sat on the mat")])
    assert len(log) == 0


def test_calibrate_delegates_to_the_estimator() -> None:
    estimator = ScriptedEstimator((0.5, 0.5, 1.0))
    tracker = WebcamTracker(estimator=estimator, camera=ScriptedCamera())
    tracker.calibrate()
    assert estimator.calibrated


def test_close_releases_the_camera() -> None:
    camera = ScriptedCamera()
    tracker = WebcamTracker(estimator=ScriptedEstimator(None), camera=camera)
    tracker.close()
    assert camera.closed


def test_affine_calibration_recovers_a_known_map() -> None:
    # A known affine map from feature to normalised screen position.
    def true_map(fx: float, fy: float) -> tuple[float, float]:
        return 0.5 * fx + 0.1 * fy + 0.2, -0.3 * fx + 0.4 * fy + 0.05

    features = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0), (0.5, 0.2)]
    targets = [true_map(fx, fy) for fx, fy in features]
    calibration = AffineCalibration.fit(features, targets)

    predicted = calibration.map((0.3, 0.7))
    expected = true_map(0.3, 0.7)
    assert predicted[0] == pytest.approx(expected[0], abs=1e-9)
    assert predicted[1] == pytest.approx(expected[1], abs=1e-9)


def test_affine_calibration_rejects_too_few_points() -> None:
    with pytest.raises(ValueError, match="at least three"):
        AffineCalibration.fit([(0.0, 0.0), (1.0, 1.0)], [(0.0, 0.0), (1.0, 1.0)])


def test_affine_calibration_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError, match="same length"):
        AffineCalibration.fit([(0.0, 0.0)], [(0.0, 0.0), (1.0, 1.0)])


def test_pixels_to_degrees_matches_the_arctangent() -> None:
    # 10 mm offset at 573 mm is close to one degree of visual angle.
    degrees = pixels_to_degrees(10.0, viewing_distance_mm=573.0, px_per_mm=1.0)
    assert degrees == pytest.approx(math.degrees(math.atan2(10.0, 573.0)))
    assert degrees == pytest.approx(1.0, abs=0.01)


def test_angular_error_and_mean() -> None:
    geometry = {"viewing_distance_mm": 573.0, "px_per_mm": 1.0, "eye_px": (0.0, 0.0)}
    one = angular_error((0.0, 0.0), (10.0, 0.0), **geometry)
    assert one == pytest.approx(1.0, abs=0.01)

    mean = mean_angular_error([(0.0, 0.0), (0.0, 0.0)], [(10.0, 0.0), (0.0, 10.0)], **geometry)
    assert mean == pytest.approx(1.0, abs=0.01)


def test_angular_error_accounts_for_where_the_points_lie() -> None:
    # Two points 300 and 400 mm to the side of the line of sight at 600 mm
    # subtend atan(400/600) - atan(300/600), not atan(100/600).
    error = angular_error(
        (300.0, 0.0), (400.0, 0.0), viewing_distance_mm=600.0, px_per_mm=1.0, eye_px=(0.0, 0.0)
    )
    expected = math.degrees(math.atan(400 / 600) - math.atan(300 / 600))
    assert error == pytest.approx(expected, abs=1e-9)
    # The angle is symmetric and does not depend on screen orientation.
    vertical = angular_error(
        (0.0, 300.0), (0.0, 400.0), viewing_distance_mm=600.0, px_per_mm=1.0, eye_px=(0.0, 0.0)
    )
    assert vertical == pytest.approx(expected, abs=1e-9)


def test_mean_angular_error_rejects_empty() -> None:
    with pytest.raises(ValueError, match="at least one"):
        mean_angular_error([], [], viewing_distance_mm=573.0, px_per_mm=1.0, eye_px=(0.0, 0.0))


def _quadratic(fx: float, fy: float) -> tuple[float, float]:
    return (
        0.2 + 0.5 * fx - 0.1 * fy + 0.3 * fx * fy - 0.2 * fx**2 + 0.05 * fy**2,
        0.1 - 0.2 * fx + 0.4 * fy + 0.1 * fx**2 - 0.05 * fx * fy + 0.2 * fy**2,
    )


def test_polynomial_calibration_recovers_a_quadratic_map() -> None:
    features = [(fx, fy) for fx in (0.0, 0.5, 1.0) for fy in (0.0, 0.5, 1.0)]
    targets = [_quadratic(*f) for f in features]
    calibration = PolynomialCalibration.fit(features, targets, degree=2, ridge=0.0)

    predicted = calibration.map((0.3, 0.7))
    expected = _quadratic(0.3, 0.7)
    assert predicted[0] == pytest.approx(expected[0], abs=1e-6)
    assert predicted[1] == pytest.approx(expected[1], abs=1e-6)


def test_polynomial_calibration_ridge_solves_with_few_points() -> None:
    # Four points are fewer than the six terms of a quadratic; ridge makes the
    # system solvable and keeps the fit close to the targets.
    features = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)]
    targets = [(0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9)]
    calibration = PolynomialCalibration.fit(features, targets, degree=2, ridge=1e-2)
    for feature, target in zip(features, targets, strict=True):
        mx, my = calibration.map(feature)
        assert mx == pytest.approx(target[0], abs=0.15)
        assert my == pytest.approx(target[1], abs=0.15)


def test_polynomial_calibration_underdetermined_without_ridge_raises() -> None:
    with pytest.raises(ValueError, match="at least"):
        PolynomialCalibration.fit(
            [(0.0, 0.0), (1.0, 1.0)], [(0.0, 0.0), (1.0, 1.0)], degree=2, ridge=0.0
        )


def test_median_feature_is_per_axis_median() -> None:
    assert median_feature([(0.0, 1.0), (2.0, 3.0), (1.0, 5.0)]) == pytest.approx((1.0, 3.0))
    with pytest.raises(ValueError, match="median"):
        median_feature([])


def test_fit_polynomial_from_fixations_recovers_a_linear_map() -> None:
    features = [(fx, fy) for fx in (0.0, 0.5, 1.0) for fy in (0.0, 0.5, 1.0)]
    fixations = [[(fx - 0.01, fy), (fx + 0.01, fy)] for fx, fy in features]
    targets = [(0.1 + 0.8 * fx, 0.1 + 0.8 * fy) for fx, fy in features]
    calibration = fit_polynomial_from_fixations(fixations, targets, ridge=0.0)

    assert isinstance(calibration, PolynomialCalibration)
    mx, my = calibration.map((0.3, 0.7))
    assert mx == pytest.approx(0.1 + 0.8 * 0.3, abs=1e-6)
    assert my == pytest.approx(0.1 + 0.8 * 0.7, abs=1e-6)


class _Landmark:
    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y


def _eye_landmarks(iris: tuple[float, float]) -> list[_Landmark]:
    """Build a 478-landmark list for the right eye with a given iris position."""
    from readsync.webcam.tracker import MediaPipeIrisEstimator

    _, corner_a, corner_b, upper, lower = MediaPipeIrisEstimator._RIGHT_EYE
    iris_idx = MediaPipeIrisEstimator._RIGHT_EYE[0]
    landmarks = [_Landmark(0.0, 0.0) for _ in range(478)]
    landmarks[corner_a] = _Landmark(0.40, 0.50)  # eye axis horizontal, width 0.10
    landmarks[corner_b] = _Landmark(0.50, 0.50)
    landmarks[upper] = _Landmark(0.45, 0.46)  # lid gap 0.08
    landmarks[lower] = _Landmark(0.45, 0.54)
    landmarks[iris_idx] = _Landmark(*iris)
    return landmarks


def _rotate(
    landmarks: list[_Landmark], angle: float, centre: tuple[float, float]
) -> list[_Landmark]:
    cos, sin = math.cos(angle), math.sin(angle)
    cx, cy = centre
    out = []
    for lm in landmarks:
        dx, dy = lm.x - cx, lm.y - cy
        out.append(_Landmark(cx + dx * cos - dy * sin, cy + dx * sin + dy * cos))
    return out


def test_eye_feature_values_in_eye_frame() -> None:
    from readsync.webcam.tracker import MediaPipeIrisEstimator

    landmarks = _eye_landmarks((0.46, 0.52))  # iris right of corner a and below centre
    fx, fy = MediaPipeIrisEstimator._eye_feature(landmarks, MediaPipeIrisEstimator._RIGHT_EYE)
    assert fx == pytest.approx(0.6)  # 0.06 along a 0.10-wide eye
    assert fy == pytest.approx(0.25)  # 0.02 below centre over a 0.08 lid gap


def test_eye_feature_is_unchanged_when_eye_and_head_roll_together() -> None:
    from readsync.webcam.tracker import MediaPipeIrisEstimator

    landmarks = _eye_landmarks((0.47, 0.52))
    upright = MediaPipeIrisEstimator._eye_feature(landmarks, MediaPipeIrisEstimator._RIGHT_EYE)
    rolled = _rotate(landmarks, math.radians(25.0), (0.45, 0.50))
    tilted = MediaPipeIrisEstimator._eye_feature(rolled, MediaPipeIrisEstimator._RIGHT_EYE)
    assert tilted[0] == pytest.approx(upright[0], abs=1e-9)
    assert tilted[1] == pytest.approx(upright[1], abs=1e-9)


def test_a_smaller_lid_gap_pushes_the_vertical_feature_away_from_zero() -> None:
    from readsync.webcam.tracker import MediaPipeIrisEstimator

    spec = MediaPipeIrisEstimator._RIGHT_EYE
    for iris_y, expected in ((0.48, -0.25), (0.52, 0.25)):  # above, then below, the corners
        landmarks = _eye_landmarks((0.46, iris_y))
        assert MediaPipeIrisEstimator._eye_feature(landmarks, spec)[1] == pytest.approx(expected)
        landmarks[spec[3]] = _Landmark(0.45, 0.47)  # lid gap 0.08 -> 0.07
        narrowed = MediaPipeIrisEstimator._eye_feature(landmarks, spec)[1]
        assert narrowed == pytest.approx(expected / 0.875)


def test_eye_openness_falls_when_the_lid_gap_shrinks() -> None:
    from readsync.webcam.tracker import MediaPipeIrisEstimator

    spec = MediaPipeIrisEstimator._RIGHT_EYE
    open_eye = _eye_landmarks((0.45, 0.50))
    open_ear = MediaPipeIrisEstimator._eye_openness(open_eye, spec)
    closing = _eye_landmarks((0.45, 0.50))
    closing[spec[3]] = _Landmark(0.45, 0.499)  # lids almost touching
    closing[spec[4]] = _Landmark(0.45, 0.501)
    assert MediaPipeIrisEstimator._eye_openness(closing, spec) < open_ear


def _matmul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _rotation_4x4(yaw: float, pitch: float, roll: float) -> list[list[float]]:
    cz, sz = math.cos(roll), math.sin(roll)
    cy, sy = math.cos(yaw), math.sin(yaw)
    cx, sx = math.cos(pitch), math.sin(pitch)
    rz = [[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]]
    ry = [[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]]
    rx = [[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]]
    r = _matmul(_matmul(rz, ry), rx)
    return [r[i] + [0.0] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def _signal(
    fx: float, fy: float, yaw: float = 0.0, pitch: float = 0.0, openness: float = 0.3
) -> GazeSignals:
    return GazeSignals(fx, fy, yaw, pitch, 0.0, openness)


def _grid_signals() -> list[GazeSignals]:
    signals = []
    for i in range(16):
        fx, fy = (i % 4) / 3.0, (i // 4) / 3.0
        yaw, pitch = (((i * 7) % 5) - 2) / 10.0, (((i * 11) % 5) - 2) / 10.0
        signals.append(_signal(fx, fy, yaw, pitch))
    return signals


def test_head_pose_round_trips_through_the_matrix() -> None:
    yaw, pitch, roll = 0.2, -0.15, 0.1
    y, p, r = head_pose_from_matrix(_rotation_4x4(yaw, pitch, roll))
    assert y == pytest.approx(yaw, abs=1e-6)
    assert p == pytest.approx(pitch, abs=1e-6)
    assert r == pytest.approx(roll, abs=1e-6)


def test_head_aware_model_compensates_head_pose() -> None:
    def true_map(s: GazeSignals) -> tuple[float, float]:
        return 0.1 + 0.6 * s.fx + 0.3 * s.yaw, 0.1 + 0.6 * s.fy - 0.2 * s.pitch

    signals = _grid_signals()
    targets = [true_map(s) for s in signals]
    model = HeadAwareGazeModel.fit(signals, targets, ridge=1e-9)

    probe = _signal(0.3, 0.7, 0.15, -0.1)
    px, py = model.map(probe)
    ex, ey = true_map(probe)
    assert px == pytest.approx(ex, abs=1e-3)
    assert py == pytest.approx(ey, abs=1e-3)


def test_head_aware_model_fits_two_poses_with_different_gain() -> None:
    # Calibrate at two head poses, each held still (constant yaw and pitch), as
    # the app does. Head pose here changes the *gain* of the iris feature, not just
    # an offset, so an additive pose term cannot fit both poses and would adhere to
    # one of them. The pose-by-feature interaction terms fit each pose's mapping.
    def true_map(s: GazeSignals) -> tuple[float, float]:
        return (
            0.1 + (0.5 + 1.0 * s.yaw) * s.fx + 0.3 * s.yaw,
            0.1 + (0.5 - 1.0 * s.pitch) * s.fy - 0.2 * s.pitch,
        )

    axis = (0.15, 0.5, 0.85)
    signals = [
        _signal(fx, fy, yaw, pitch)
        for yaw, pitch in ((0.0, 0.1), (0.5, -0.2))
        for fy in axis
        for fx in axis
    ]
    model = HeadAwareGazeModel.fit(signals, [true_map(s) for s in signals], ridge=1e-6)

    # The model must be accurate at *both* calibrated poses, not only the last one.
    for yaw, pitch in ((0.0, 0.1), (0.5, -0.2)):
        probe = _signal(0.3, 0.7, yaw, pitch)
        px, py = model.map(probe)
        ex, ey = true_map(probe)
        assert px == pytest.approx(ex, abs=1e-2)
        assert py == pytest.approx(ey, abs=1e-2)


def test_cross_validated_error_is_small_for_consistent_data() -> None:
    signals = _grid_signals()
    targets = [(0.1 + 0.6 * s.fx + 0.3 * s.yaw, 0.1 + 0.6 * s.fy) for s in signals]
    assert cross_validated_error(signals, targets, ridge=1e-6) < 0.02


def test_pose_drift_is_zero_within_range_and_grows_outside() -> None:
    model = HeadAwareGazeModel(
        coeffs_x=[0.0] * 12,
        coeffs_y=[0.0] * 12,
        pose_lo=(math.radians(-5.0), 0.0, 0.0),
        pose_hi=(math.radians(5.0), 0.0, 0.0),
    )
    # Within the calibrated yaw range there is no drift.
    assert model.pose_drift_degrees(_signal(0.5, 0.5, yaw=0.0)) == pytest.approx(0.0)
    # 12 degrees of yaw is 7 degrees beyond the +5 degree edge of the range.
    drift = model.pose_drift_degrees(_signal(0.5, 0.5, yaw=math.radians(12.0)))
    assert drift == pytest.approx(7.0, abs=1e-6)


def test_grouped_cross_validation_holds_out_all_of_a_targets_poses() -> None:
    # Two head poses per target; the target depends on yaw, so the model must use
    # the yaw term. Grouping by target holds out both poses of a target together.
    signals: list[GazeSignals] = []
    targets: list[tuple[float, float]] = []
    groups: list[int] = []
    for pose_shift in (0.0, 0.12):
        for i, s in enumerate(_grid_signals()):
            signals.append(GazeSignals(s.fx, s.fy, s.yaw + pose_shift, s.pitch, 0.0, 0.3))
            targets.append((0.1 + 0.6 * s.fx + 0.3 * (s.yaw + pose_shift), 0.1 + 0.6 * s.fy))
            groups.append(i)
    error = cross_validated_error(signals, targets, ridge=1e-6, groups=groups)
    assert error < 0.05


def test_aggregate_signals_is_per_field_median() -> None:
    samples = [
        _signal(0.0, 1.0, openness=0.2),
        _signal(2.0, 3.0, openness=0.4),
        _signal(1.0, 5.0, openness=0.3),
    ]
    agg = aggregate_signals(samples)
    assert (agg.fx, agg.fy, agg.openness) == pytest.approx((1.0, 3.0, 0.3))


def test_fit_head_aware_aggregates_then_fits() -> None:
    targets = [(0.1 + 0.8 * ((i % 4) / 3.0), 0.1 + 0.8 * ((i // 4) / 3.0)) for i in range(16)]
    per_target = []
    for i in range(16):
        fx, fy = (i % 4) / 3.0, (i // 4) / 3.0
        per_target.append([_signal(fx - 0.01, fy), _signal(fx + 0.01, fy)])
    model = fit_head_aware(per_target, targets, ridge=1e-9)

    assert isinstance(model, HeadAwareGazeModel)
    mx, my = model.map(_signal(0.3, 0.7))
    assert mx == pytest.approx(0.1 + 0.8 * 0.3, abs=1e-3)
    assert my == pytest.approx(0.1 + 0.8 * 0.7, abs=1e-3)


def test_average_feature_is_the_mean() -> None:
    assert average_feature([(0.0, 0.0), (1.0, 2.0), (2.0, 4.0)]) == pytest.approx((1.0, 2.0))


def test_average_feature_rejects_empty() -> None:
    with pytest.raises(ValueError, match="at least one feature"):
        average_feature([])


def test_fit_from_fixations_averages_then_fits() -> None:
    # A known affine map; each target sees a few noisy-looking but symmetric samples
    # that average back to the true feature.
    def true_map(fx: float, fy: float) -> tuple[float, float]:
        return 0.4 * fx + 0.2 * fy + 0.1, 0.1 * fx + 0.5 * fy + 0.05

    true_features = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)]
    fixations = [[(fx - 0.01, fy), (fx + 0.01, fy)] for fx, fy in true_features]
    targets = [true_map(fx, fy) for fx, fy in true_features]

    calibration = fit_from_fixations(fixations, targets)
    predicted = calibration.map((0.3, 0.6))
    expected = true_map(0.3, 0.6)
    assert predicted[0] == pytest.approx(expected[0], abs=1e-6)
    assert predicted[1] == pytest.approx(expected[1], abs=1e-6)


def test_fit_from_fixations_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="same length"):
        fit_from_fixations([[(0.0, 0.0)]], [(0.0, 0.0), (1.0, 1.0)])


def test_estimator_maps_signals_with_a_head_aware_model_and_flags_blinks() -> None:
    from readsync.webcam import MediaPipeIrisEstimator

    signals = [
        GazeSignals(fx=0.2 + 0.6 * nx, fy=0.1 + 0.5 * ny, yaw=y, pitch=0.0, roll=0.0, openness=0.3)
        for y in (0.0, 0.2)
        for nx in (0.1, 0.5, 0.9)
        for ny in (0.1, 0.5, 0.9)
    ]
    targets = [(0.1 + 0.8 * ((s.fx - 0.2) / 0.6), (s.fy - 0.1) / 0.5) for s in signals]
    model = HeadAwareGazeModel.fit(signals, targets)
    estimator = MediaPipeIrisEstimator(model=model)

    open_eye = GazeSignals(fx=0.5, fy=0.35, yaw=0.1, pitch=0.0, roll=0.0, openness=0.3)
    nx, ny, confidence = estimator.estimate_from_signals(open_eye)
    assert (nx, ny) == pytest.approx(model.map(open_eye))
    assert confidence == 1.0

    blink = GazeSignals(fx=0.5, fy=0.35, yaw=0.1, pitch=0.0, roll=0.0, openness=0.05)
    assert estimator.estimate_from_signals(blink)[2] == 0.0

    turned = GazeSignals(fx=0.5, fy=0.35, yaw=0.2 + math.radians(20), pitch=0.0, roll=0.0,
                         openness=0.3)
    assert estimator.estimate_from_signals(turned)[2] == 0.0


def test_estimator_falls_back_to_the_iris_calibration_and_needs_one() -> None:
    from readsync.webcam import MediaPipeIrisEstimator

    calibration = AffineCalibration.fit(
        [(0.4, 0.4), (0.6, 0.4), (0.4, 0.6), (0.6, 0.6)],
        [(0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8)],
    )
    signals = GazeSignals(fx=0.5, fy=0.5, yaw=0.0, pitch=0.0, roll=0.0, openness=0.3)
    nx, ny, confidence = MediaPipeIrisEstimator(calibration=calibration).estimate_from_signals(
        signals
    )
    assert (nx, ny, confidence) == pytest.approx((0.5, 0.5, 1.0))
    assert MediaPipeIrisEstimator().estimate_from_signals(signals) is None


def test_an_off_screen_estimate_is_clamped_and_marked_invalid() -> None:
    tracker = _running_tracker(ScriptedEstimator((1.3, 0.5, 1.0)))
    sample = tracker.poll(0.0)
    assert sample is not None and not sample.valid
    assert sample.x == pytest.approx(999)


def _first_difference(a: object, b: object, where: str = "") -> str | None:
    """The path to the first value that differs, with floats equal to within rounding."""
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return where or "the top-level keys"
        for key in a:
            found = _first_difference(a[key], b[key], f"{where}.{key}" if where else key)
            if found is not None:
                return found
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return where
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            found = _first_difference(x, y, f"{where}[{i}]")
            if found is not None:
                return found
        return None
    if isinstance(a, float) and isinstance(b, float):
        return None if math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-15) else where
    return None if a == b else where


def test_the_browser_parity_fixture_matches_the_python_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Node tests hold the browser port to this committed fixture, so it must
    # still be what the Python code produces. Floats are compared to within
    # rounding because sum() became compensated in Python 3.12, which moves the
    # last digit of some values on 3.10 and 3.11.
    folder = _ROOT / "web-demo" / "test"
    spec = importlib.util.spec_from_file_location(
        "make_parity_fixture", folder / "make_parity_fixture.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "path", list(sys.path))  # the generator prepends src/
    spec.loader.exec_module(module)
    fresh = json.loads(json.dumps(module.build()))
    committed = json.loads((folder / "fixtures" / "parity.json").read_text(encoding="utf-8"))
    difference = _first_difference(fresh, committed)
    assert difference is None, (
        f"web-demo/test/fixtures/parity.json differs from the Python code at {difference}; "
        "regenerate it with python web-demo/test/make_parity_fixture.py"
    )


def test_the_model_hash_matches_the_browser_demo_pin() -> None:
    # The browser demo vendors the same model file, so both sides must name the
    # same URL and pin the same digest.
    manifest = (_ROOT / "web-demo" / "scripts" / "assets-manifest.mjs").read_text(
        encoding="utf-8"
    )
    url = re.search(r'const MODEL_URL =\s*"([^"]+)"\s*\+\s*"([^"]+)";', manifest)
    assert url is not None
    assert url.group(1) + url.group(2) == FACE_LANDMARKER_URL
    pin = re.search(r'MODEL_URL,\s*"models/face_landmarker\.task",\s*"([0-9a-f]{64})"', manifest)
    assert pin is not None
    assert pin.group(1) == FACE_LANDMARKER_SHA256


def _browser_constants() -> dict[str, object]:
    """The numbers and arrays of numbers that the browser demo's record.js exports."""
    source = (_ROOT / "web-demo" / "public" / "js" / "record.js").read_text(encoding="utf-8")
    found = re.findall(r"^export const (\w+) = (-?[\d.]+|\[[-\d., ]+\]);$", source, re.MULTILINE)
    return {name: json.loads(value) for name, value in found}


def _live_demo_constants(*names: str) -> dict[str, object]:
    """The named constants of examples/webcam_live_demo.py, read from its source.

    Importing the demo needs OpenCV, which the test jobs without the webcam extra
    do not install.
    """
    source = (_ROOT / "examples" / "webcam_live_demo.py").read_text(encoding="utf-8")
    found: dict[str, object] = {}
    for node in ast.parse(source).body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target, value = node.targets[0], node.value
        if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple):
            pairs = list(zip(target.elts, value.elts, strict=True))
        else:
            pairs = [(target, value)]
        for name, item in pairs:
            if isinstance(name, ast.Name) and name.id in names:
                literal = ast.literal_eval(item)
                found[name.id] = list(literal) if isinstance(literal, tuple) else literal
    return found


def test_the_demos_and_the_estimator_share_their_thresholds() -> None:
    # Each keeps its own copy of these values, so a change to one must be made to
    # all, and the documentation of both demos gives the same thresholds.
    browser = _browser_constants()
    estimator = MediaPipeIrisEstimator()
    assert browser["BLINK_OPENNESS"] == estimator.blink_openness
    assert browser["DRIFT_LIMIT_DEG"] == estimator.max_pose_drift_deg
    names = ("BLINK_OPENNESS", "DRIFT_LIMIT_DEG", "EMA_ALPHA", "FX_RANGE", "FY_RANGE")
    assert _live_demo_constants(*names) == {name: browser[name] for name in names}


def _record_loads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Replace FaceLandmarker's creation, which needs mediapipe, with a record of it."""
    loaded: list[Path] = []

    def create(self: MediaPipeIrisEstimator, path: Path) -> object:
        loaded.append(path)
        return object()

    monkeypatch.setattr(MediaPipeIrisEstimator, "_create_landmarker", create)
    return loaded


def test_prepare_loads_a_model_file_with_the_expected_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = tmp_path / "face_landmarker.task"
    model.write_bytes(b"model bytes")
    loaded = _record_loads(monkeypatch)
    digest = hashlib.sha256(b"model bytes").hexdigest().upper()
    MediaPipeIrisEstimator(model_path=str(model), expected_sha256=digest).prepare()
    assert loaded == [model]


def test_prepare_refuses_a_model_file_with_another_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = tmp_path / "face_landmarker.task"
    model.write_bytes(b"a damaged download")
    loaded = _record_loads(monkeypatch)
    with pytest.raises(RuntimeError, match=f"{FACE_LANDMARKER_SHA256} was expected"):
        MediaPipeIrisEstimator(model_path=str(model)).prepare()
    assert loaded == []


def test_prepare_skips_the_hash_check_when_none_is_expected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = tmp_path / "another_build.task"
    model.write_bytes(b"another build")
    loaded = _record_loads(monkeypatch)
    MediaPipeIrisEstimator(model_path=str(model), expected_sha256=None).prepare()
    assert loaded == [model]


def test_a_model_first_loaded_at_a_frame_is_checked_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without prepare(), the model is loaded when the first frame is processed.
    model = tmp_path / "face_landmarker.task"
    model.write_bytes(b"a damaged download")
    loaded = _record_loads(monkeypatch)
    with pytest.raises(RuntimeError, match=f"{FACE_LANDMARKER_SHA256} was expected"):
        MediaPipeIrisEstimator(model_path=str(model)).signals(object())
    assert loaded == []


def test_the_model_is_loaded_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = tmp_path / "another_build.task"
    model.write_bytes(b"another build")
    loaded = _record_loads(monkeypatch)
    estimator = MediaPipeIrisEstimator(model_path=str(model), expected_sha256=None)
    estimator.prepare()
    estimator.prepare()
    assert loaded == [model]


def test_prepare_reports_a_missing_model_file(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="not found"):
        MediaPipeIrisEstimator(model_path=str(tmp_path / "missing.task")).prepare()


class DescribedEstimator(ScriptedEstimator):
    """A scripted estimator that describes itself for the session record."""

    def describe(self) -> dict[str, object]:
        return {"estimator": "scripted"}


def test_a_webcam_session_records_its_settings_and_calibration(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "s.log", key=new_data_key())
    tracker = WebcamTracker(
        estimator=DescribedEstimator((0.5, 0.5, 1.0)),
        camera=ScriptedCamera(),
        screen_size=(1000, 800),
        max_rate_hz=29.97,
        calibration_note="cv_error=0.0179 poses=2 targets=9",
    )
    session = ReadingSession(
        participant="p-anon-01",
        tracker=tracker,
        presenter=HeadlessPresenter(seconds_per_passage=0.2),
        log=log,
    )
    session.run([Passage(id="p1", text="the cat sat on the mat")])
    events = log.events()
    start = next(e for e in events if e["type"] == "session_start")
    assert start["tracker"] == {
        "backend": "webcam",
        "screen_size": [1000, 800],
        "max_rate_hz": 29.97,
        "min_confidence": 0.5,
        "frame_timeout": 5.0,
        "estimator": {"estimator": "scripted"},
    }
    calibrations = [e["detail"] for e in events if e["type"] == "calibration"]
    assert calibrations == ["cv_error=0.0179 poses=2 targets=9"]


def test_an_estimator_without_describe_is_recorded_by_its_class_name() -> None:
    tracker = WebcamTracker(estimator=ScriptedEstimator(None), camera=ScriptedCamera())
    assert tracker.describe()["estimator"] == "ScriptedEstimator"
    assert tracker.last_calibration_message is None


def test_an_estimators_own_calibration_message_takes_precedence() -> None:
    class CalibratingEstimator(ScriptedEstimator):
        def calibrate(self) -> None:
            self.last_calibration_message = "fitted in the session: cv_error=0.0210"

    tracker = WebcamTracker(
        estimator=CalibratingEstimator(None),
        camera=ScriptedCamera(),
        calibration_note="fitted before the session",
    )
    assert tracker.last_calibration_message == "fitted before the session"
    tracker.calibrate()
    assert tracker.last_calibration_message == "fitted in the session: cv_error=0.0210"


def _mapped_from_description(
    described: dict[str, object], values: dict[str, float]
) -> tuple[float, float]:
    """Recompute a described map from its named terms and coefficients."""
    terms = described["terms"]
    assert isinstance(terms, list)
    products = [
        math.prod(values[factor] for factor in term.split("*")) if term != "1" else 1.0
        for term in terms
    ]
    mapped = []
    for axis in ("coeffs_x", "coeffs_y"):
        coeffs = described[axis]
        assert isinstance(coeffs, list)
        mapped.append(sum(c * p for c, p in zip(coeffs, products, strict=True)))
    return mapped[0], mapped[1]


def test_each_map_records_the_term_that_each_coefficient_multiplies() -> None:
    features = [(fx, fy) for fx in (0.0, 0.5, 1.0) for fy in (0.0, 0.5, 1.0)]
    targets = [_quadratic(*f) for f in features]
    signals = _grid_signals()
    head_aware = HeadAwareGazeModel.fit(signals, [(s.fx + s.yaw, s.fy) for s in signals])
    probe = _signal(0.3, 0.7, 0.15, -0.1)
    values = {"fx": probe.fx, "fy": probe.fy, "yaw": probe.yaw, "pitch": probe.pitch}
    cases = [
        (AffineCalibration.fit(features, targets), (probe.fx, probe.fy), "affine"),
        (PolynomialCalibration.fit(features, targets), (probe.fx, probe.fy), "polynomial"),
    ]
    for calibration, feature, name in cases:
        described = calibration.describe()
        assert described["model"] == name
        assert _mapped_from_description(described, values) == pytest.approx(
            calibration.map(feature)
        )
    described = head_aware.describe()
    assert described["model"] == "head-aware"
    assert _mapped_from_description(described, values) == pytest.approx(head_aware.map(probe))
    assert described["pose_lo"] == list(head_aware.pose_lo)
    assert described["pose_hi"] == list(head_aware.pose_hi)


def _installed(monkeypatch: pytest.MonkeyPatch, versions: dict[str, str]) -> None:
    """Make importlib.metadata report these distributions, and only these, as installed."""

    def version(name: str) -> str:
        if name not in versions:
            raise importlib.metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(importlib.metadata, "version", version)


def test_the_estimator_records_the_model_file_by_name_and_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_file = tmp_path / "face_landmarker.task"
    model_file.write_bytes(b"model bytes")
    signals = _grid_signals()
    model = HeadAwareGazeModel.fit(signals, [(s.fx, s.fy) for s in signals])
    _installed(monkeypatch, {"mediapipe": "0.10.35"})
    described = MediaPipeIrisEstimator(model=model, model_path=str(model_file)).describe()
    assert described == {
        "estimator": "mediapipe-face-landmarker",
        "mediapipe": "0.10.35",
        "model_file": "face_landmarker.task",
        "model_sha256": hashlib.sha256(b"model bytes").hexdigest(),
        "num_faces": 1,
        "blink_openness": 0.15,
        "max_pose_drift_deg": 12.0,
        "mapping": model.describe(),
    }


def test_the_estimator_records_a_missing_model_file_and_map_as_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch, {})
    described = MediaPipeIrisEstimator(model_path=str(tmp_path / "missing.task")).describe()
    assert described["mediapipe"] is None
    assert described["model_sha256"] is None
    assert described["mapping"] is None
    calibration = AffineCalibration.fit(
        [(0.4, 0.4), (0.6, 0.4), (0.4, 0.6), (0.6, 0.6)],
        [(0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8)],
    )
    with_calibration = MediaPipeIrisEstimator(calibration=calibration).describe()
    assert with_calibration["mapping"] == calibration.describe()


def test_the_estimator_records_the_model_when_it_also_has_a_calibration() -> None:
    # estimate_from_signals maps with the model when the estimator has both.
    signals = _grid_signals()
    model = HeadAwareGazeModel.fit(signals, [(s.fx, s.fy) for s in signals])
    calibration = AffineCalibration.fit(
        [(0.4, 0.4), (0.6, 0.4), (0.4, 0.6), (0.6, 0.6)],
        [(0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8)],
    )
    described = MediaPipeIrisEstimator(model=model, calibration=calibration).describe()
    assert described["mapping"] == model.describe()
