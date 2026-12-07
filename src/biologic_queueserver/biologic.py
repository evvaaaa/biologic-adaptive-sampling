from typing import Annotated as A, Any

from ophyd_async.core import Command, SignalR, SignalRW, StandardReadableFormat as Format, StrictEnum, TriggerableCommand


from numpy import ndarray

from secop_ophyd.devices import (
    AcquisitionChannelType as ChannelT,
    ParameterMemberType as ParamMemberT,
    ParameterType as ParamT,
    PropertyType as PropT,
    SECoPAcquisitionChannelDevice,
    SECoPAcquisitionControllerDevice,
    SECoPNodeDevice,
    SECoPReadableDevice,
)


class TimeChannel_Status_0_Enum(StrictEnum):
    """status.0 enum for `TimeChannel`."""

    IDLE = "IDLE"
    WARN = "WARN"
    BUSY = "BUSY"
    ERROR = "ERROR"


class PotentialChannel_Status_0_Enum(StrictEnum):
    """status.0 enum for `PotentialChannel`."""

    IDLE = "IDLE"
    WARN = "WARN"
    BUSY = "BUSY"
    ERROR = "ERROR"


class CurrentChannel_Status_0_Enum(StrictEnum):
    """status.0 enum for `CurrentChannel`."""

    IDLE = "IDLE"
    WARN = "WARN"
    BUSY = "BUSY"
    ERROR = "ERROR"


class CycleChannel_Status_0_Enum(StrictEnum):
    """status.0 enum for `CycleChannel`."""

    IDLE = "IDLE"
    WARN = "WARN"
    BUSY = "BUSY"
    ERROR = "ERROR"


class SequenceChannel_Status_0_Enum(StrictEnum):
    """status.0 enum for `SequenceChannel`."""

    IDLE = "IDLE"
    WARN = "WARN"
    BUSY = "BUSY"
    ERROR = "ERROR"


class FrequencyChannel_Status_0_Enum(StrictEnum):
    """status.0 enum for `FrequencyChannel`."""

    IDLE = "IDLE"
    WARN = "WARN"
    BUSY = "BUSY"
    ERROR = "ERROR"


class BiologicQueueQueue_Status_0_Enum(StrictEnum):
    """status.0 enum for `BiologicQueueQueue`."""

    IDLE = "IDLE"
    PREPARED = "PREPARED"
    HELD = "HELD"
    WARN = "WARN"
    BUSY = "BUSY"
    PREPARING = "PREPARING"
    ERROR = "ERROR"
    STOP_FAILED = "STOP_FAILED"


class PotentiostatMonitor_Status_0_Enum(StrictEnum):
    """status.0 enum for `PotentiostatMonitor`."""

    IDLE = "IDLE"
    WARN = "WARN"
    ERROR = "ERROR"


class GalvanostatMonitor_Status_0_Enum(StrictEnum):
    """status.0 enum for `GalvanostatMonitor`."""

    IDLE = "IDLE"
    WARN = "WARN"
    ERROR = "ERROR"


class TimeChannel(SECoPAcquisitionChannelDevice):
    """Acquisition channel t of the technique queue"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[TimeChannel_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[float], ParamT(), Format.HINTED_SIGNAL]  # Acquisition time of the latest sample; Unit: (s)
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)
    n_points: A[SignalR[int], ParamT()]  # Number of samples currently buffered

    # SECoP Commands
    get_data: Command[[], ndarray]
    """Return all buffered sample times [s], oldest first

    Call as: get_data.execute(wait_for_idle: bool = False) -> ndarray
    """


class PotentialChannel(SECoPAcquisitionChannelDevice):
    """Acquisition channel potential of the technique queue"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[PotentialChannel_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[float], ParamT(), Format.HINTED_SIGNAL]  # Mean potential of the latest update_interval; Unit: (V)
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)
    n_points: A[SignalR[int], ParamT()]  # Number of samples currently buffered
    update_interval: A[SignalRW[float], ParamT()]
    # Acquisition time per value update; value is the mean of the samples recorded in each interval. 0
    # publishes every sample; Unit: (s)

    # SECoP Commands
    get_data: Command[[], ndarray]
    """Return all buffered potentials [V], oldest first

    Call as: get_data.execute(wait_for_idle: bool = False) -> ndarray
    """


class CurrentChannel(SECoPAcquisitionChannelDevice):
    """Acquisition channel current of the technique queue"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[CurrentChannel_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[float], ParamT(), Format.HINTED_SIGNAL]  # Mean current of the latest update_interval; Unit: (A)
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)
    n_points: A[SignalR[int], ParamT()]  # Number of samples currently buffered
    update_interval: A[SignalRW[float], ParamT()]
    # Acquisition time per value update; value is the mean of the samples recorded in each interval. 0
    # publishes every sample; Unit: (s)

    # SECoP Commands
    get_data: Command[[], ndarray]
    """Return all buffered currents [A], oldest first

    Call as: get_data.execute(wait_for_idle: bool = False) -> ndarray
    """


class CycleChannel(SECoPAcquisitionChannelDevice):
    """Acquisition channel cycle of the technique queue"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[CycleChannel_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[int], ParamT(), Format.HINTED_SIGNAL]  # Cycle index of the latest sample
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)
    n_points: A[SignalR[int], ParamT()]  # Number of samples currently buffered

    # SECoP Commands
    get_data: Command[[], ndarray]
    """Return the cycle index of all buffered samples, oldest first

    Call as: get_data.execute(wait_for_idle: bool = False) -> ndarray
    """


class SequenceChannel(SECoPAcquisitionChannelDevice):
    """Acquisition channel sequence of the technique queue"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[SequenceChannel_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[int], ParamT(), Format.HINTED_SIGNAL]  # Run number of the latest sample
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)
    n_points: A[SignalR[int], ParamT()]  # Number of samples currently buffered

    # SECoP Commands
    get_data: Command[[], ndarray]
    """Return the run number of all buffered samples, oldest first

    Call as: get_data.execute(wait_for_idle: bool = False) -> ndarray
    """


class FrequencyChannel(SECoPAcquisitionChannelDevice):
    """Acquisition channel frequency of the technique queue"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[FrequencyChannel_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[float], ParamT(), Format.HINTED_SIGNAL]  # Mean excitation frequency of the latest update_interval; Unit: (Hz)
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)
    n_points: A[SignalR[int], ParamT()]  # Number of samples currently buffered
    update_interval: A[SignalRW[float], ParamT()]
    # Acquisition time per value update; value is the mean of the samples recorded in each interval. 0
    # publishes every sample; Unit: (s)

    # SECoP Commands
    get_data: Command[[], ndarray]
    """Return all buffered frequencies [Hz], oldest first

    Call as: get_data.execute(wait_for_idle: bool = False) -> ndarray
    """


class BiologicQueueQueue(SECoPAcquisitionControllerDevice):
    """Editable linked technique queue"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    acquisition_channels: A[SignalR[str], PropT()]
    _implementation_url: A[SignalR[str], PropT()]
    _spares: A[SignalR[bool], PropT()]

    # Module Parameters
    status_0: A[SignalR[BiologicQueueQueue_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)
    queue: A[SignalR[str], ParamT()]  # Pending items as JSON array, the running or held item first; members: id, technique, parameters, state
    history: A[SignalR[str], ParamT()]
    # Finished runs of the current or latest acquisition (cleared by go) as JSON array; members: sequence,
    # id, technique, parameters, state (done, stopped, failed, interrupted, edited), started, ended (unix
    # time)

    queue_length: A[SignalR[int], ParamT()]  # Number of pending items including the running one
    current_item: A[SignalR[str], ParamT()]  # Id of the running or held item; empty when idle
    current_technique: A[SignalR[str], ParamT()]  # Technique of the running or held item
    current_sequence: A[SignalR[int], ParamT()]  # Run number of the running item; matches the sequence channel
    device_synced: A[SignalR[bool], ParamT()]  # True when the device holds the pending items as listed in queue
    connected: A[SignalR[bool], ParamT()]  # Whether the most recent device request succeeded
    connection_error: A[SignalR[str], ParamT()]  # Last connection error

    # SECoP Commands
    go: TriggerableCommand
    """Start the pending items, loading them first if not prepared, or resume a held queue. No-op while
    busy
    """
    prepare_: TriggerableCommand
    """Load the queue onto the device without starting it; returns at once
    
    Status shows PREPARING during the upload, then PREPARED (or ERROR). A
    running acquisition is stopped first.
    """
    hold: TriggerableCommand
    """Pause the running item; go resumes it
    """
    submit: Command[[dict[str, Any]], list[Any]]
    """Add a JSON item or array of items at position (-1 appends); return their ids

    Call as: submit.execute(*, position: int = None, items: str, wait_for_idle: bool = False) -> list[Any]
    """
    remove: Command[[list[Any]], None]
    """Delete pending items by ID. In Frappy GUI, enter one ID per field.

    Call as: remove.execute(arg: list[Any], wait_for_idle: bool = False) -> None
    """
    move: Command[[dict[str, Any]], None]
    """Move pending items to position (index after taking them out), keeping their given order

    Call as: move.execute(*, position: int, ids: list[Any], wait_for_idle: bool = False) -> None
    """
    edit: Command[[dict[str, Any]], None]
    """Merge a JSON object of parameters into an item; the running item only if the device supports it
    
    Changing the running item ends its run (history state ``edited``, old
    parameters) and continues the item as a new run with the new parameters,
    so every run number in the sequence channel has one set of parameters.

    Call as: edit.execute(*, id: str, parameters: str, wait_for_idle: bool = False) -> None
    """
    clear: TriggerableCommand
    """Delete all pending items; the running item continues
    """
    get_schema: Command[[], str]
    """Return the JSON schema of a queue item

    Call as: get_schema.execute(wait_for_idle: bool = False) -> str
    """

    # Acquisition Channels
    cycle: A[CycleChannel, ChannelT("cycle", "queue_cycle")]
    t: A[TimeChannel, ChannelT("t", "queue_t")]
    current: A[CurrentChannel, ChannelT("current", "queue_current")]
    frequency: A[FrequencyChannel, ChannelT("frequency", "queue_frequency")]
    sequence: A[SequenceChannel, ChannelT("sequence", "queue_sequence")]
    potential: A[PotentialChannel, ChannelT("potential", "queue_potential")]


class PotentiostatMonitor(SECoPReadableDevice):
    """Present cell potential"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[PotentiostatMonitor_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[float], ParamT(), Format.HINTED_SIGNAL]  # Present cell potential; Unit: (V)
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)


class GalvanostatMonitor(SECoPReadableDevice):
    """Present cell current"""

    # Module Properties
    description: A[SignalR[str], PropT()]
    features: A[SignalR[ndarray], PropT()]
    implementation: A[SignalR[str], PropT()]
    interface_classes: A[SignalR[ndarray], PropT()]
    _implementation_url: A[SignalR[str], PropT()]

    # Module Parameters
    status_0: A[SignalR[GalvanostatMonitor_Status_0_Enum], ParamMemberT("status", "0")]  # current status of the module
    status_1: A[SignalR[str], ParamMemberT("status", "1")]  # current status of the module
    value: A[SignalR[float], ParamT(), Format.HINTED_SIGNAL]  # Present cell current; Unit: (A)
    pollinterval: A[SignalRW[float], ParamT()]  # default poll interval; Unit: (s)


class Biologic_potentiostat(SECoPNodeDevice):
    """BioLogic potentiostat"""

    # Module Devices
    queue: BiologicQueueQueue
    potentiostat: PotentiostatMonitor
    galvanostat: GalvanostatMonitor

    # Node Properties
    description: A[SignalR[str], PropT()]
    equipment_id: A[SignalR[str], PropT()]
    firmware: A[SignalR[str], PropT()]
    _cfg_url: A[SignalR[str], PropT()]
