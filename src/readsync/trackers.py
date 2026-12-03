"""Eye-tracker backends behind a small common interface.

The session is written against a ``Tracker`` protocol, so the experiment logic
does not depend on a particular device and runs with no hardware at all.

``NullTracker`` produces synthetic gaze for development and tests and must never
be used to collect data. ``EyeLinkTracker`` drives an SR Research EyeLink through
pylink, following SR Research's documented call sequence. A whole session runs
in pylink's dummy mode, in which the backend skips calibration and the drift
check, as SR Research's examples do. Calibration, the drift check and recording
still have to be validated with a tracker. pylink is imported only when the
tracker connects, so importing this module never requires it. Other backends,
such as the webcam tracker in ``readsync.webcam``, implement the same protocol.
"""

from __future__ import annotations

import math
import re
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .dataviewer import ias_file_name, trial_end_messages, trial_start_messages, write_ias
from .text import InterestArea

__all__ = ["GazeSample", "Tracker", "NullTracker", "EyeLinkTracker", "MINIMAL_SAMPLE_DATA"]

# The EyeLink reports a coordinate equal to this value when an eye is lost, for
# example during a blink. pylink exposes it as ``pylink.MISSING_DATA``. It is
# repeated here so the validity logic can be tested without the SDK.
_MISSING_DATA = -32768.0

# The eyes recorded, by the code that pylink's eyeAvailable() returns: LEFT_EYE,
# RIGHT_EYE and BINOCULAR. It returns -1 when no eye is recorded.
_RECORDED_EYES = {0: "the left eye", 1: "the right eye", 2: "both eyes"}
# The codes under which the eye that drives the session's events is recorded.
_USABLE_EYES: dict[str | None, tuple[int, ...]] = {
    None: (0, 1, 2),
    "left": (0, 2),
    "right": (1, 2),
}

# The TRIAL_RESULT that closes a trial, by the status the session gives it:
# pylink's TRIAL_OK and TRIAL_ERROR. A trial without a status counts as completed.
_TRIAL_RESULTS: dict[object, int] = {None: 0, "completed": 0, "aborted": -1}

#: The sample fields of a minimal data file: the gaze of each recorded eye and
#: the status flags, without pupil size. Pass it as ``file_sample_data`` to
#: :class:`EyeLinkTracker` where a study's approval asks for the minimum.
MINIMAL_SAMPLE_DATA = "LEFT,RIGHT,GAZE,STATUS"

# The fields that pylink sends or documents for file_sample_data, and RAW, which
# SR Research's examples add on EyeLink 1000 and later trackers.
_SAMPLE_FIELDS = frozenset(
    {
        "LEFT", "RIGHT", "GAZE", "GAZERES", "HREF", "PUPIL", "RAW", "AREA",
        "HTARGET", "STATUS", "BUTTON", "INPUT",
    }
)
# The session reads gaze alone from the link.
_LINK_SAMPLE_DATA = "LEFT,RIGHT,GAZE,STATUS"
_FILE_EVENT_FILTER = "LEFT,RIGHT,FIXATION,SACCADE,BLINK,MESSAGE,BUTTON,INPUT"
_PARSE_TYPE = "GAZE"


@dataclass(frozen=True)
class GazeSample:
    """One gaze estimate. ``t`` is the time in seconds on the tracker's own clock,
    or the session time for a tracker without one. ``x`` and ``y`` are pixels,
    and ``valid`` is false during blinks or track loss."""

    t: float
    x: float
    y: float
    valid: bool = True


@runtime_checkable
class Tracker(Protocol):
    """The minimal interface the session needs from an eye-tracker.

    ``connect`` and ``calibrate`` run once, before the first passage. ``close``
    runs once at the end, even after an error, and may follow a ``connect``
    that raised or was never reached, so it must cope with a connection that
    never opened. ``start_recording`` and ``stop_recording`` bracket each
    passage. ``stop_recording`` runs even when the passage fails, but not when
    ``start_recording`` raises, so a ``start_recording`` that raises must first
    stop any recording it began. While a passage is shown, ``poll(t)`` is
    called once per display frame with the session time ``t``. It returns the
    newest sample, or ``None`` when there is none, and may return the same
    sample on consecutive frames, which the quality report counts as stale. A
    sample's ``t`` is on the tracker's own clock, or is the ``t`` passed in for
    a tracker without one (see :class:`GazeSample`).

    Further members are optional and looked up at run time, outside this
    protocol. ``screen_size`` is the ``(width, height)`` pixel frame of the
    gaze, and the session refuses a presenter window of another size.
    ``describe()`` returns the settings recorded with ``session_start``.
    ``begin_trial(trial_id, areas)`` opens each passage's trial before its
    drift check. ``end_trial(variables)`` closes it after the questions, or at
    once when the session stops during the trial. ``variables`` holds the
    trial's ``passage``, ``condition`` and ``status``, which is ``completed``
    or ``aborted``, and may hold more trial variables. ``drift_correct()`` runs
    before each passage, while the tracker is idle, and returns the measured
    error, or ``None`` when the check was aborted or escalated to a
    recalibration. ``last_drift_status`` is the check's status code, non-zero
    in those cases. While ``repeat_drift_check`` is true after a check, the
    session runs the check again. ``last_calibration_message`` is logged after
    ``calibrate``, and again after a drift check that was escalated or changed
    it.
    """

    def connect(self) -> None: ...
    def calibrate(self) -> None: ...
    def start_recording(self) -> None: ...
    def stop_recording(self) -> None: ...
    def poll(self, t: float) -> GazeSample | None: ...
    def close(self) -> None: ...


class NullTracker:
    """A hardware-free tracker that returns deterministic synthetic gaze.

    It traces a slow left-to-right sweep so that sessions, logging and export can
    be exercised end to end without a device. It returns a sample at every poll
    while recording, so its rate is the presenter's frame rate. It is for
    development and testing only and must never be used to collect research data.

    Parameters
    ----------
    width, height:
        The frame, in pixels, in which the synthetic gaze moves.
    rate_hz:
        Deprecated and ignored, because the presenter's frame rate sets the
        rate. Passing it, or reading or setting the ``rate_hz`` attribute,
        issues a ``DeprecationWarning``.
    """

    def __init__(
        self, *, width: int = 1920, height: int = 1080, rate_hz: int | None = None
    ) -> None:
        if rate_hz is not None:
            warnings.warn(
                "NullTracker ignores rate_hz: it returns a sample at every poll while "
                "recording, so its rate is the presenter's frame rate. Leave rate_hz out.",
                DeprecationWarning,
                stacklevel=2,
            )
        self.width = width
        self.height = height
        self._rate_hz = 60 if rate_hz is None else rate_hz
        self._recording = False

    @property
    def rate_hz(self) -> int:
        """Deprecated and without effect: the rate given to the constructor, 60
        by default."""
        self._warn_rate_hz()
        return self._rate_hz

    @rate_hz.setter
    def rate_hz(self, value: int) -> None:
        self._warn_rate_hz()
        self._rate_hz = value

    @staticmethod
    def _warn_rate_hz() -> None:
        warnings.warn(
            "NullTracker.rate_hz is deprecated and has no effect: the tracker returns a "
            "sample at every poll while recording, so its rate is the presenter's frame rate.",
            DeprecationWarning,
            stacklevel=3,
        )

    def connect(self) -> None:
        return None

    def calibrate(self) -> None:
        return None

    def start_recording(self) -> None:
        self._recording = True

    def stop_recording(self) -> None:
        self._recording = False

    def poll(self, t: float) -> GazeSample | None:
        if not self._recording:
            return None
        x = (t * 200.0) % self.width
        y = self.height / 2 + 20.0 * math.sin(t * 2.0)
        return GazeSample(t=t, x=x, y=y, valid=True)

    def close(self) -> None:
        return None

    def describe(self) -> dict[str, object]:
        """The settings the session records with its start, which mark the gaze
        as synthetic."""
        return {"backend": "null", "synthetic": True}


_EDF_STEM = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]{0,7}")


def _validate_edf_name(name: str) -> str:
    """Return a legal EyeLink Host PC data-file name, or raise ``ValueError``.

    pylink's ``openDataFile`` documents an MS-DOS style name: at most eight
    characters, using only ASCII letters, digits and the underscore, and the
    EyeLink library refuses an underscore as the first character. Checking this
    before a session starts turns a failure on the Host PC into a clear error.
    An optional ``.edf`` suffix is accepted and normalised.
    """
    stem = name[:-4] if name.lower().endswith(".edf") else name
    if not _EDF_STEM.fullmatch(stem):
        raise ValueError(
            "EDF name must be 1 to 8 ASCII letters, digits or underscores, not "
            f"starting with an underscore, optionally with a .edf suffix. Got {name!r}"
        )
    return f"{stem}.edf"


def _sample_fields(fields: str) -> str:
    """Check a ``file_sample_data`` list and return it as it is sent.

    The names may be separated by commas or spaces, as pylink documents, and
    are compared ignoring case. A repeated name is kept once.
    """
    names = list(dict.fromkeys(name for name in re.split(r"[,\s]+", fields.upper()) if name))
    unknown = [name for name in names if name not in _SAMPLE_FIELDS]
    if unknown:
        raise ValueError(
            f"file_sample_data can name only {', '.join(sorted(_SAMPLE_FIELDS))}, "
            f"not {', '.join(unknown)}"
        )
    missing = [name for name in ("LEFT", "RIGHT", "GAZE") if name not in names]
    if missing:
        raise ValueError(
            f"file_sample_data lacks {', '.join(missing)}. It must include LEFT, RIGHT "
            "and GAZE, so that the data file keeps the gaze of every recorded eye."
        )
    return ",".join(names)


def _gaze_from_components(
    x: float,
    y: float,
    time_ms: float,
    t0_ms: float = 0.0,
    *,
    missing: float = _MISSING_DATA,
) -> GazeSample:
    """Build a :class:`GazeSample` from raw EyeLink sample components.

    Gaze is reported in the display's pixel coordinates with a top-left origin and
    y pointing down, which is the convention the interest areas use, so no axis
    flip is needed. A coordinate equal to ``missing`` marks a blink or track loss
    and yields ``valid=False``. ``time_ms`` and ``t0_ms`` are Host PC times in
    milliseconds, and the sample time is returned in seconds after ``t0_ms``.
    The backend passes no ``t0_ms``, so the time stays on the Host PC clock and
    ``t * 1000`` is the sample's timestamp in the EDF file. This is pure, so the
    time base and the validity rule are tested without the device.
    """
    valid = x != missing and y != missing
    return GazeSample(t=(time_ms - t0_ms) / 1000.0, x=float(x), y=float(y), valid=valid)


class EyeLinkTracker:
    """Backend for SR Research EyeLink trackers over pylink.

    It follows the documented pylink call sequence for configuration,
    calibration, link sampling and the data-file transfer. Its calls are tested
    against stand-ins for pylink. Where pylink is installed, a test also runs a
    whole session in pylink's dummy mode. In dummy mode, the backend skips
    calibration and the drift check, as SR Research's examples do, so
    calibration, the drift check and recording with a tracker have not yet
    been validated.

    pylink is imported lazily in :meth:`connect`, so importing this module never
    requires the SDK. The Host PC is reached over a dedicated Ethernet link at
    ``address`` through pylink's own transport, which does not use Python's
    sockets, so an active ``NetworkGuard`` does not block it. That link carries
    only local hardware traffic.

    The session runs each passage as one trial, and recording covers the
    passage only. :meth:`begin_trial` writes the passage's interest-area set
    beside the local copy of the EDF file, naming it after that file and the
    trial's position in the session. It then sends the ``TRIALID`` and
    ``!V IAREA FILE`` messages. :meth:`end_trial` sends the trial variables and
    ``TRIAL_RESULT``. With these messages, EyeLink Data Viewer splits the
    recording by passage and loads the session's word boxes (see
    :mod:`readsync.dataviewer`).

    Parameters
    ----------
    address:
        The Host PC address. The SR Research default is ``100.1.1.1``.
    sample_rate:
        Samples per second requested from the tracker, for example 1000.
        :meth:`connect` raises ``RuntimeError`` when the tracker does not
        report success for this or any other setting.
    calibration:
        The calibration layout, for example ``HV9`` for nine points or ``HV5``.
    screen_size:
        Display size in pixels. It sets the tracker's coordinate system so gaze is
        reported in the same pixels as the interest areas.
    edf_name:
        Name of the raw data file written on the Host PC and fetched on
        :meth:`close`. Validated against the Host PC filename limit.
    receive_to:
        Local path for the fetched data file. Defaults to ``edf_name`` in the
        working directory. Give each session its own local data file.
        :meth:`connect` refuses one that already exists, because pylink would
        save the new data file under another, unused name. With
        ``interest_area_files``, it also refuses one that has interest-area
        sets named after it, because the new session's sets would take their
        names. Names are compared ignoring case, as on Windows and macOS. A
        message in the data file names each set after this file, so with
        ``interest_area_files`` the file's name must contain no whitespace and
        have at most 105 characters before its extension.
    graphics:
        A ready-made calibration graphics environment. Without either this or
        ``graphics_factory``, pylink's built-in SDL graphics are used. They need
        SDL2 libraries, which pylink's wheels do not include and the EyeLink
        Developers Kit installs. They draw in a full-screen window of their
        own, which stays open until :meth:`close`.
    graphics_factory:
        Called with the connected pylink ``EyeLink`` object to build the
        calibration graphics, because SR Research's PsychoPy graphics class needs
        that object. To calibrate in the experiment's own window, as SR
        Research's PsychoPy examples do, install the
        ``psychopy-eyelink-coregraphics`` package, which SR Research publishes
        on PyPI, and pass
        ``lambda link: EyeLinkCoreGraphicsPsychoPy(link, presenter.window)``.
        On a Mac with a Retina display, the factory should also call the
        object's ``fixMacRetinaDisplay()``, as those examples do.
    dummy:
        Connect in pylink's dummy mode, which simulates a tracker, to test an
        experiment without hardware. Calibration and the drift checks are
        skipped, no gaze arrives and no data file is fetched, and the session's
        start record notes the mode. Never use it to collect data.
    interest_area_files:
        Write each trial's interest-area set beside the local EDF file and name it
        in the trial's messages. Set to ``False`` to send the trial messages alone.
    eye:
        The eye whose gaze drives the session's word and region events:
        ``"left"``, ``"right"`` or ``None``. With ``None``, a binocular sample
        uses the right eye and a monocular one the eye recorded. With a named
        eye, a sample without that eye's data is invalid, and
        :meth:`start_recording` raises ``RuntimeError`` when the tracker does
        not record that eye. The data file keeps every recorded eye either way.
    file_sample_data:
        The sample fields saved in the data file, as a list such as
        ``"LEFT,RIGHT,GAZE,AREA,STATUS"``. With ``None``, the fields that pylink
        selects on connecting stay in place. pylink 2.2 selects pupil area
        (``AREA``) among them, which pupil-size analyses need and which cannot
        be added after the session. Pass :data:`MINIMAL_SAMPLE_DATA` where a
        study's approval asks for the minimum. A list must include
        ``LEFT``, ``RIGHT`` and ``GAZE``, and an unknown field raises
        ``ValueError``.
    """

    def __init__(
        self,
        *,
        address: str = "100.1.1.1",
        sample_rate: int = 1000,
        calibration: str = "HV9",
        screen_size: tuple[int, int] = (1920, 1080),
        edf_name: str = "readsync",
        receive_to: str | None = None,
        graphics: object | None = None,
        graphics_factory: Callable[[Any], object] | None = None,
        dummy: bool = False,
        interest_area_files: bool = True,
        eye: str | None = None,
        file_sample_data: str | None = None,
    ) -> None:
        if eye not in (None, "left", "right"):
            raise ValueError(f"eye must be 'left', 'right' or None, got {eye!r}")
        self.address = address
        self.sample_rate = sample_rate
        self.calibration = calibration
        self.screen_size = screen_size
        self.edf_name = _validate_edf_name(edf_name)
        if interest_area_files and receive_to is not None:
            # A name that the trial messages cannot carry fails here, before the
            # session starts. The 9999th trial's set has the longest name checked.
            ias_file_name(receive_to, 9999)
        self.receive_to = receive_to
        self.graphics = graphics
        self.graphics_factory = graphics_factory
        self.dummy = dummy
        self.interest_area_files = interest_area_files
        self.eye = eye
        self.file_sample_data = (
            None if file_sample_data is None else _sample_fields(file_sample_data)
        )
        self._pylink: Any = None
        self._link: Any = None
        self._missing: float = _MISSING_DATA
        self._data_file_open = False
        # Whether calibration, a trial or recording has begun, after which the
        # data file holds more than its configuration and close() fetches it.
        self._data_file_used = False
        self._graphics_open = False
        self._trials = 0
        self.last_calibration_message: str | None = None
        self.last_drift_status: int | None = None
        self.repeat_drift_check = False
        self.host_version: str | None = None

    def connect(self) -> None:
        """Connect to the Host PC, open the data file and configure the tracker.

        Raises ``FileExistsError`` when an earlier session's local data file or
        interest-area sets already use this session's names, before the Host PC
        is reached. Raises ``RuntimeError`` when the tracker cannot open the
        data file or does not report success for a setting.
        """
        try:
            import pylink
        except ImportError as exc:
            raise RuntimeError(
                "pylink is not installed. Install the SR Research SDK on the lab "
                "machine, or use NullTracker for development."
            ) from exc
        self._refuse_earlier_files()
        self._configure(pylink)

    def _local_edf(self) -> Path:
        """The local path of the data file, beside which the interest-area sets go."""
        return Path(self.receive_to or self.edf_name)

    def _refuse_earlier_files(self) -> None:
        """Refuse names that an earlier session's local files already use.

        Names are compared ignoring case, as on Windows and macOS. Only the
        sets that :meth:`begin_trial` would name are matched, so a set such as
        ``P1_PRAC_001.ias`` beside ``P1.edf`` belongs to another session.
        """
        local = self._local_edf()
        names = [re.escape(local.name)]
        if self.interest_area_files:
            names.append(rf"{re.escape(local.stem)}_[0-9]{{3,}}\.ias")
        taken = re.compile("|".join(names), re.IGNORECASE)
        found: list[Path] = []
        if local.parent.is_dir():
            found = sorted(path for path in local.parent.iterdir() if taken.fullmatch(path.name))
        if found:
            raise FileExistsError(
                f"{found[0]} is from an earlier session. Give each session its own "
                "receive_to, or its own edf_name when receive_to is not set, so that "
                "its data file and interest-area sets do not take another session's names."
            )

    def _configure(self, pylink: Any) -> None:
        self._pylink = pylink
        self._missing = float(pylink.MISSING_DATA)
        self._link = pylink.EyeLink(None if self.dummy else self.address)
        # SR Research's examples put the tracker in offline (idle) mode before
        # opening the data file and sending configuration commands.
        self._link.setOfflineMode()
        error = self._link.openDataFile(self.edf_name)
        if error:
            raise RuntimeError(f"the EyeLink could not open {self.edf_name} (error {error})")
        self._data_file_open = True
        # Imported here, because the package may not have defined its version
        # yet when it imports this module.
        from . import __version__

        # Data Viewer's Inspector shows a preamble line that starts with
        # RECORDED BY, so the data file names the software that wrote it.
        self._command(f"add_file_preamble_text 'RECORDED BY readsync {__version__}'")
        # pylink's dummy mode has no Host PC to ask.
        self.host_version = None if self.dummy else str(self._link.getTrackerVersionString())
        width, height = self.screen_size
        coords = f"0 0 {width - 1} {height - 1}"
        self._command(f"sample_rate {self.sample_rate}")
        self._command(f"calibration_type = {self.calibration}")
        self._command(f"screen_pixel_coords = {coords}")
        self._link.sendMessage(f"DISPLAY_COORDS {coords}")
        self._command(f"recording_parse_type = {_PARSE_TYPE}")
        self._command(f"file_event_filter = {_FILE_EVENT_FILTER}")
        if self.file_sample_data is not None:
            self._command(f"file_sample_data = {self.file_sample_data}")
        self._command(f"link_sample_data = {_LINK_SAMPLE_DATA}")

    def _command(self, command: str) -> None:
        """Send a configuration command, or raise ``RuntimeError`` unless its result is 0."""
        result = self._link.sendCommand(command)
        # sendCommand() returns the command's result. pylink documents 0,
        # OK_RESULT, as the result of a command that succeeded, under
        # commandResult(), so any other result means that the setting may not
        # have taken effect. Which result a tracker gives for a setting it
        # refuses has not been checked.
        if result != 0:
            raise RuntimeError(
                f"the EyeLink returned {result} for {command!r}, not 0 for success, so the "
                "setting may not have taken effect"
            )

    def calibrate(self) -> None:
        if self._link is None:
            raise RuntimeError("connect() must be called before calibrate()")
        if self.dummy:
            # With no tracker, pylink's setup screen can wait indefinitely and its
            # drift check raises "Invalid tracker mode", so SR Research's examples
            # skip both in dummy mode. The message marks the log and the quality
            # report.
            self.last_calibration_message = "not calibrated: pylink dummy mode"
            return
        if not self._graphics_open:
            graphics = self.graphics
            if graphics is None and self.graphics_factory is not None:
                graphics = self.graphics_factory(self._link)
            if graphics is not None:
                self._pylink.openGraphicsEx(graphics)
            else:
                self._pylink.openGraphics(self.screen_size)
            self._graphics_open = True
        self._data_file_used = True
        self._link.doTrackerSetup()
        # The Host PC reports the last calibration or validation outcome as a
        # text message. Keeping it lets the session log it and the per-session
        # quality report include it.
        self.last_calibration_message = str(self._link.getCalibrationMessage())

    def drift_correct(self) -> float | None:
        """Run a drift check at screen centre and return the reported error.

        The session calls this before each passage, while the tracker is idle.
        The result is a check: ``applyDriftCorrect`` is not called, so the
        calibration is left unchanged. ``doDriftCorrect`` returns a non-zero
        status when the check was aborted or escalated to a full recalibration,
        in which case no error value applies and ``None`` is returned.
        Otherwise, the first number in the Host PC's calibration message is
        returned as the error. The message format and the unit of that number
        still have to be confirmed against the device. In pylink's dummy mode,
        the check is skipped and ``None`` is returned with no status.

        Escape opens the Setup menu, and ``doDriftCorrect`` then returns
        pylink's ``ESC_KEY``. As in SR Research's examples, the check is then
        repeated: this check sets ``repeat_drift_check``, and the session runs
        another, so recording starts only after a check that was not escaped.
        A lost link, or a break that pylink reports, such as Ctrl-C, raises
        ``RuntimeError``.
        """
        self.repeat_drift_check = False
        if self._link is None or self.dummy:
            return None
        if not self._link.isConnected() or self._link.breakPressed():
            raise RuntimeError(
                "the EyeLink link was lost, or pylink reported a break, before the drift check"
            )
        width, height = self.screen_size
        status = int(self._link.doDriftCorrect(width // 2, height // 2, 1, 1))
        self.last_drift_status = status
        message = str(self._link.getCalibrationMessage())
        if status != 0:
            # The check was aborted or escalated into a full recalibration, so
            # refresh the stored outcome for the session to log.
            self.last_calibration_message = message
            self.repeat_drift_check = status == self._pylink.ESC_KEY
            return None
        for token in message.replace("=", " ").split():
            try:
                return float(token)
            except ValueError:
                continue
        return None

    def start_recording(self) -> None:
        """Start recording and check that the eye the session uses is recorded.

        As in SR Research's examples, the eyes recorded are read once samples
        have had 100 ms to arrive. When no eye is recorded, or ``eye`` names one
        that is not, recording stops and ``RuntimeError`` is raised, because
        every sample would be invalid.
        """
        if self._link is None:
            raise RuntimeError("connect() must be called before start_recording()")
        self._link.setOfflineMode()
        error = self._link.startRecording(1, 1, 1, 1)
        if error:
            raise RuntimeError(f"EyeLink startRecording failed with code {error}")
        self._data_file_used = True
        self._pylink.beginRealTimeMode(100)
        # Let a few samples arrive before the passage is drawn.
        self._pylink.pumpDelay(100)
        recorded = int(self._link.eyeAvailable())
        if recorded not in _USABLE_EYES[self.eye]:
            # SR Research's examples stop recording before abandoning a trial.
            self.stop_recording()
            if recorded in _RECORDED_EYES:
                problem = f"eye={self.eye!r}, but the EyeLink records {_RECORDED_EYES[recorded]}"
            else:
                problem = "the EyeLink records no eye"
            raise RuntimeError(f"{problem}, so every sample would be invalid")

    def poll(self, t: float) -> GazeSample | None:
        if self._link is None:
            return None
        sample = self._link.getNewestSample()
        if sample is None:
            return None
        right = self.eye in (None, "right") and sample.isRightSample()
        left = self.eye in (None, "left") and sample.isLeftSample()
        if right:
            gaze_x, gaze_y = sample.getRightEye().getGaze()
        elif left:
            gaze_x, gaze_y = sample.getLeftEye().getGaze()
        else:
            gaze_x = gaze_y = self._missing
        return _gaze_from_components(
            gaze_x, gaze_y, float(sample.getTime()), missing=self._missing
        )

    def send_message(self, text: str) -> None:
        """Write a timestamped message into the data file for synchronisation.

        The Host PC stamps the message in the same clock as the gaze samples, so a
        message is how an on-screen event is aligned with the eye record. Route
        session markers here with :class:`readsync.markers.EyeLinkMarkerSink`.
        """
        if self._link is not None:
            self._link.sendMessage(text)

    def begin_trial(self, trial_id: str, areas: Sequence[InterestArea]) -> None:
        """Open a trial in the data file and attach its interest areas.

        Called by the session before the passage's drift check. The messages
        are written whether or not the tracker is recording, as in SR Research's
        trial structure. The interest-area set is written beside the local data
        file, named after it and the trial's position in the session (see
        :func:`readsync.dataviewer.ias_file_name`).
        """
        self._trials += 1
        self._data_file_used = True
        ias_file = None
        if self.interest_area_files:
            # connect() refuses names that an earlier session used.
            local_edf = self._local_edf()
            ias_file = ias_file_name(local_edf, self._trials)
            write_ias(areas, local_edf.parent / ias_file)
        for message in trial_start_messages(trial_id, ias_file):
            self.send_message(message)

    def describe(self) -> dict[str, object]:
        """The settings the session records with its start.

        The sample rate, the calibration and the data and event lists are the
        settings sent to the tracker. ``file_sample_data`` is ``None`` when
        pylink's own sample fields were kept. ``host_version`` is the version
        string that the Host PC reported on connecting, and ``None`` in dummy
        mode. ``pylink`` is the version of pylink in use, or ``None`` when
        pylink gives none. ``local_edf`` is the name of the local copy of the
        data file, without its folder. The event CSV repeats this record
        unencrypted, and a folder can name the computer's user.
        """
        pylink_version = getattr(self._pylink, "__version__", None)
        return {
            "backend": "eyelink",
            "manufacturer": "SR Research",
            "dummy": self.dummy,
            "host_version": self.host_version,
            "pylink": pylink_version if isinstance(pylink_version, str) else None,
            "screen_size": list(self.screen_size),
            "sample_rate": self.sample_rate,
            "calibration": self.calibration,
            "eye": self.eye,
            "edf": self.edf_name,
            "local_edf": self._local_edf().name,
            "file_sample_data": self.file_sample_data,
            "link_sample_data": _LINK_SAMPLE_DATA,
            "file_event_filter": _FILE_EVENT_FILTER,
            "parse_type": _PARSE_TYPE,
        }

    def end_trial(self, variables: Mapping[str, object] | None = None) -> None:
        """Attach the trial variables and close the trial in the data file.

        Each variable whose value is not ``None`` is sent as a ``!V TRIAL_VAR``
        message, whatever its name. The trial's ``status`` sets its
        ``TRIAL_RESULT``: 0 for ``completed`` and -1 for ``aborted``, pylink's
        ``TRIAL_OK`` and ``TRIAL_ERROR``. A trial without a status is closed as
        completed, and any other status raises ``ValueError`` before anything
        is sent.
        """
        status = (variables or {}).get("status")
        result = _TRIAL_RESULTS.get(status)
        if result is None:
            raise ValueError(
                f"a trial's status must be 'completed' or 'aborted', got {status!r}"
            )
        for message in trial_end_messages(variables, result=result):
            self.send_message(message)

    def stop_recording(self) -> None:
        if self._link is None:
            return
        self._pylink.pumpDelay(100)
        self._link.stopRecording()
        self._pylink.endRealTimeMode()

    def close(self) -> None:
        """Close and fetch the data file, then release the link and the graphics.

        The data file is fetched once calibration, a trial or recording has
        begun. A data file that holds only its configuration, after a refused
        setting or calibration graphics that failed to open, stays on the Host
        PC, so that the session can be run again under the same names. Even
        when the transfer fails, the link is closed and the calibration
        graphics are released. The error still propagates, and the data file
        stays on the Host PC under ``edf_name``. In dummy mode, no file is
        fetched. Closing a tracker that is not connected does nothing.
        """
        if self._link is None:
            return
        # Cleared first, so that a second close() does nothing even when this
        # one fails.
        link, self._link = self._link, None
        try:
            link.setOfflineMode()
            self._pylink.msecDelay(500)
            if self._data_file_open:
                self._data_file_open = False
                link.closeDataFile()
                if not self.dummy and self._data_file_used:
                    link.receiveDataFile(self.edf_name, self.receive_to or self.edf_name)
        finally:
            try:
                link.close()
            finally:
                if self._graphics_open:
                    self._graphics_open = False
                    self._pylink.closeGraphics()
