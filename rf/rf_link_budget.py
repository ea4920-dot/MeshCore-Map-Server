"""Standalone free-space RF link-budget calculations.

These calculations do not apply terrain, Fresnel clearance, or propagation
losses beyond the values explicitly supplied by the caller.
"""

import math
from dataclasses import dataclass

SPEED_OF_LIGHT_M_S = 299_792_458
THERMAL_NOISE_DENSITY_DBM_HZ = -174.0

MODEL_ASSUMPTIONS = (
    "Free-space path loss describes unobstructed free-space spreading only.",
    "Terrain LOS and Fresnel clearance are separate geometric evidence and are not applied here.",
    "Diffraction, clutter, fading, interference, polarization, and other propagation effects are not modelled.",
    "All radio parameters must be supplied; no antenna gain, loss, power, or sensitivity is assumed.",
    "Positive link margin means predicted power exceeds supplied sensitivity, not that delivery will succeed.",
)


def _finite_number(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _positive_number(name, value):
    number = _finite_number(name, value)
    if number <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return number


def _finite_result(name, value):
    if not math.isfinite(value):
        raise OverflowError(f"Calculated {name} is outside the finite numeric range")
    return value


@dataclass(frozen=True)
class RadioPathParameters:
    """Required, direction-specific radio parameters for one link direction."""

    transmit_power_dbm: float
    transmit_antenna_gain_dbi: float
    receive_antenna_gain_dbi: float
    transmit_system_loss_db: float
    receive_system_loss_db: float
    receiver_sensitivity_dbm: float

    def __post_init__(self):
        for field in (
            "transmit_power_dbm",
            "transmit_antenna_gain_dbi",
            "receive_antenna_gain_dbi",
            "transmit_system_loss_db",
            "receive_system_loss_db",
            "receiver_sensitivity_dbm",
        ):
            object.__setattr__(
                self, field, _finite_number(field, getattr(self, field))
            )
        if self.transmit_system_loss_db < 0:
            raise ValueError("transmit_system_loss_db must not be negative")
        if self.receive_system_loss_db < 0:
            raise ValueError("receive_system_loss_db must not be negative")


@dataclass(frozen=True)
class LinkBudgetResult:
    distance_m: float
    frequency_hz: float
    free_space_path_loss_db: float
    received_signal_power_dbm: float
    receiver_sensitivity_dbm: float
    link_margin_db: float


@dataclass(frozen=True)
class BidirectionalLinkBudgetResult:
    a_to_b: LinkBudgetResult
    b_to_a: LinkBudgetResult
    minimum_link_margin_db: float


def free_space_path_loss_db(distance_m, frequency_hz):
    """Return free-space path loss in dB for metres and hertz.

    Zero distance is undefined for the point-to-point free-space model and is
    rejected rather than being represented as a finite path loss.
    """
    distance = _positive_number("distance_m", distance_m)
    frequency = _positive_number("frequency_hz", frequency_hz)
    # Log-domain form of 20*log10(4*pi*d*f/c), avoiding d*f overflow.
    return _finite_result(
        "free-space path loss",
        math.fsum((
            20 * math.log10(4 * math.pi),
            20 * math.log10(distance),
            20 * math.log10(frequency),
            -20 * math.log10(SPEED_OF_LIGHT_M_S),
        )),
    )


def received_signal_power_dbm(parameters, path_loss_db):
    """Calculate received power in dBm from explicit gains, losses and path loss."""
    if not isinstance(parameters, RadioPathParameters):
        raise ValueError("parameters must be a RadioPathParameters instance")
    path_loss = _finite_number("path_loss_db", path_loss_db)
    return _finite_result(
        "received signal power",
        math.fsum((
            parameters.transmit_power_dbm,
            parameters.transmit_antenna_gain_dbi,
            parameters.receive_antenna_gain_dbi,
            -parameters.transmit_system_loss_db,
            -parameters.receive_system_loss_db,
            -path_loss,
        )),
    )


def estimate_receiver_sensitivity_dbm(
    bandwidth_hz, noise_figure_db, required_snr_db
):
    """Estimate sensitivity from thermal noise, noise figure and required SNR.

    The -174 dBm/Hz reference approximates thermal noise density near 290 K.
    This estimate is only as representative as the supplied bandwidth, noise
    figure, and required SNR; it is not a hard-coded LoRa receiver sensitivity.
    """
    bandwidth = _positive_number("bandwidth_hz", bandwidth_hz)
    noise_figure = _finite_number("noise_figure_db", noise_figure_db)
    required_snr = _finite_number("required_snr_db", required_snr_db)
    if noise_figure < 0:
        raise ValueError("noise_figure_db must not be negative")
    return _finite_result(
        "receiver sensitivity",
        math.fsum((
            THERMAL_NOISE_DENSITY_DBM_HZ,
            10 * math.log10(bandwidth),
            noise_figure,
            required_snr,
        )),
    )


def calculate_link_margin_db(received_signal_power_dbm, receiver_sensitivity_dbm):
    """Return received power minus the explicit receiver sensitivity in dB."""
    received = _finite_number(
        "received_signal_power_dbm", received_signal_power_dbm
    )
    sensitivity = _finite_number("receiver_sensitivity_dbm", receiver_sensitivity_dbm)
    return _finite_result("link margin", received - sensitivity)


def calculate_link_budget(distance_m, frequency_hz, parameters):
    """Calculate one directional link using explicit radio parameters."""
    if not isinstance(parameters, RadioPathParameters):
        raise ValueError("parameters must be a RadioPathParameters instance")
    distance = _positive_number("distance_m", distance_m)
    frequency = _positive_number("frequency_hz", frequency_hz)
    path_loss = free_space_path_loss_db(distance, frequency)
    received = received_signal_power_dbm(parameters, path_loss)
    margin = calculate_link_margin_db(
        received, parameters.receiver_sensitivity_dbm
    )
    return LinkBudgetResult(
        distance_m=distance,
        frequency_hz=frequency,
        free_space_path_loss_db=path_loss,
        received_signal_power_dbm=received,
        receiver_sensitivity_dbm=parameters.receiver_sensitivity_dbm,
        link_margin_db=margin,
    )


def calculate_bidirectional_link_budget(
    distance_m, frequency_hz, a_to_b_parameters, b_to_a_parameters
):
    """Calculate asymmetric A→B and B→A budgets and return the smaller margin."""
    a_to_b = calculate_link_budget(distance_m, frequency_hz, a_to_b_parameters)
    b_to_a = calculate_link_budget(distance_m, frequency_hz, b_to_a_parameters)
    return BidirectionalLinkBudgetResult(
        a_to_b=a_to_b,
        b_to_a=b_to_a,
        minimum_link_margin_db=min(a_to_b.link_margin_db, b_to_a.link_margin_db),
    )
