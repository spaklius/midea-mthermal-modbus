"""Sensor entities for the Midea M-Thermal (Modbus) integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .coordinator import MideaConfigEntry, MideaCoordinator
from .entity import MideaDescriptionMixin, MideaEntity
from .registers import (
    HYDRAULIC_SUBMODELS,
    NOT_FITTED_8,
    NOT_FITTED_16,
    OPERATING_STATE_NAMES,
    OPERATION_MODE_NAMES,
    REG_COMPRESSOR_FREQ,
    REG_ERROR,
    REG_ERROR2,
    REG_OPERATING_STATE,
    REG_OPERATION_MODE,
    REG_T1_OUTLET,
    REG_TW_IN,
    decode_error_code_2,
    error_code,
    error_text,
    to_signed,
)


@dataclass(frozen=True, kw_only=True)
class MideaSensorDescription(MideaDescriptionMixin, SensorEntityDescription):
    """Describe how to decode one sensor from the register cache."""

    signed: bool = False
    scale: float = 1.0
    temp: bool = False  # temperature register that follows the resolution bit
    extra_invalid: tuple[int, ...] = ()
    pair: tuple[int, int] | None = None  # (high register, low register)
    byte: str | None = None  # "low" / "high"
    half_res: bool = False  # byte value is x2 when the resolution bit is set
    value_map: dict[int, str] | None = None
    value_fn: Callable[[MideaCoordinator], Any] | None = None
    attr_fn: Callable[[MideaCoordinator], dict[str, Any]] | None = None
    precision: int | None = None


def _temp(
    key: str,
    name: str,
    address: int,
    *,
    extra_invalid: tuple[int, ...] = (),
    enabled: bool = True,
    enabled_fn=None,
    category: EntityCategory | None = None,
) -> MideaSensorDescription:
    return MideaSensorDescription(
        key=key,
        name=name,
        address=address,
        temp=True,
        extra_invalid=extra_invalid,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=enabled,
        enabled_fn=enabled_fn,
        entity_category=category,
        suggested_display_precision=1,
    )


def _energy(
    key: str, name: str, high: int, low: int, *, enabled: bool = True, enabled_fn=None
) -> MideaSensorDescription:
    return MideaSensorDescription(
        key=key,
        name=name,
        pair=(high, low),
        scale=1,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=enabled,
        enabled_fn=enabled_fn,
        precision=2,
        suggested_display_precision=2,
    )


def _power(
    key: str, name: str, address: int, *, enabled: bool = True, enabled_fn=None
) -> MideaSensorDescription:
    return MideaSensorDescription(
        key=key,
        name=name,
        address=address,
        scale=0.01,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=enabled,
        enabled_fn=enabled_fn,
        precision=2,
        suggested_display_precision=2,
    )


def _ratio(
    key: str, name: str, address: int, *, enabled: bool = True, enabled_fn=None
) -> MideaSensorDescription:
    return MideaSensorDescription(
        key=key,
        name=name,
        address=address,
        scale=0.01,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:chart-bell-curve",
        entity_registry_enabled_default=enabled,
        enabled_fn=enabled_fn,
        precision=2,
        suggested_display_precision=2,
    )


def _diag(
    key: str,
    name: str,
    address: int,
    *,
    enabled: bool = True,
    icon: str | None = None,
    byte: str | None = None,
    signed: bool = False,
    unit: str | None = None,
    scale: float = 1.0,
    half_res: bool = False,
) -> MideaSensorDescription:
    return MideaSensorDescription(
        key=key,
        name=name,
        address=address,
        byte=byte,
        signed=signed,
        scale=scale,
        half_res=half_res,
        native_unit_of_measurement=unit,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=enabled,
        icon=icon,
    )


def _odu_power(coordinator: MideaCoordinator) -> float | None:
    current = coordinator.raw(118)
    voltage = coordinator.raw(119)
    if current is None or voltage is None:
        return None
    return float(current * voltage)


def _curve_target(address: int) -> Callable[[MideaCoordinator], float | None]:
    """Climate curve target (136/137): 0.1 C register, 255 = not fitted in 1 C mode."""

    def value(coordinator: MideaCoordinator) -> float | None:
        raw = coordinator.raw(address)
        if raw is None:
            return None
        if not coordinator.high_res_temperature and raw in (NOT_FITTED_8, 0x7F):
            return None
        return coordinator.decode_temperature(raw, (NOT_FITTED_16,))

    return value


def _delta_t(coordinator: MideaCoordinator) -> float | None:
    outlet = coordinator.temperature(REG_T1_OUTLET)
    inlet = coordinator.temperature(REG_TW_IN)
    if outlet is None or inlet is None:
        return None
    return round(outlet - inlet, 1)


def _error_attrs(coordinator: MideaCoordinator) -> dict[str, Any]:
    raw = coordinator.raw(REG_ERROR)
    raw2 = coordinator.raw(REG_ERROR2)
    return {
        "raw": raw,
        "code": error_code(raw),
        "error_code_2_raw": raw2,
        "error_code_2": decode_error_code_2(raw2) if raw2 is not None else None,
        "error_code_2_details": (raw2 >> 8) & 0x0F if raw2 else None,
    }


def _cop_filtered(coordinator: MideaCoordinator) -> float | None:
    """COP capped at 10: the controller reports spikes while ramping."""
    raw = coordinator.raw(151)
    if raw is None:
        return None
    cop = raw * 0.01
    if 0 < cop <= 10:
        return round(cop, 2)
    return None


def _status_attrs(coordinator: MideaCoordinator) -> dict[str, Any]:
    return {
        "compressor_frequency": coordinator.raw(REG_COMPRESSOR_FREQ),
        "operating_state": OPERATING_STATE_NAMES.get(
            coordinator.raw(REG_OPERATING_STATE) or 0
        ),
        "defrosting": coordinator.bit(128, 1),
    }


SENSORS: tuple[MideaSensorDescription, ...] = (
    # --- status --------------------------------------------------------------
    MideaSensorDescription(
        key="operation_mode",
        name="Operation mode",
        address=REG_OPERATION_MODE,
        device_class=SensorDeviceClass.ENUM,
        options=list(OPERATION_MODE_NAMES.values()),
        value_map=OPERATION_MODE_NAMES,
        icon="mdi:heat-pump",
        attr_fn=_status_attrs,
    ),
    MideaSensorDescription(
        key="operating_state",
        name="Operating state",
        address=REG_OPERATING_STATE,
        device_class=SensorDeviceClass.ENUM,
        options=list(OPERATING_STATE_NAMES.values()),
        value_map=OPERATING_STATE_NAMES,
        icon="mdi:state-machine",
    ),
    MideaSensorDescription(
        key="error",
        name="Error",
        address=REG_ERROR,
        value_fn=lambda c: error_text(c.raw(REG_ERROR)),
        attr_fn=_error_attrs,
        icon="mdi:alert-circle-outline",
    ),
    MideaSensorDescription(
        key="compressor_frequency",
        name="Compressor frequency",
        address=REG_COMPRESSOR_FREQ,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    MideaSensorDescription(
        key="target_frequency",
        name="Compressor target frequency",
        address=132,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
    ),
    MideaSensorDescription(
        key="fan_speed",
        name="Fan speed",
        address=102,
        native_unit_of_measurement="rpm",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
    ),
    MideaSensorDescription(
        key="fan2_speed",
        name="Fan 2 speed",
        address=197,
        native_unit_of_measurement="rpm",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
        entity_registry_enabled_default=False,
    ),
    MideaSensorDescription(
        key="exv1_opening",
        name="Expansion valve 1 opening",
        address=103,
        native_unit_of_measurement="P",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:valve",
    ),
    MideaSensorDescription(
        key="exv2_opening",
        name="Expansion valve 2 opening",
        address=195,
        native_unit_of_measurement="P",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:valve",
        entity_registry_enabled_default=False,
    ),
    MideaSensorDescription(
        key="exv3_opening",
        name="Expansion valve 3 opening",
        address=196,
        native_unit_of_measurement="P",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:valve",
        entity_registry_enabled_default=False,
    ),
    # --- temperatures ----------------------------------------------------------
    _temp("water_inlet_temperature", "Water inlet temperature (Tw_in)", 104),
    _temp("water_outlet_temperature", "Water outlet temperature (Tw_out)", 105),
    _temp(
        "condenser_temperature",
        "Condenser temperature (T3)",
        106,
        extra_invalid=(NOT_FITTED_16,),
    ),
    _temp("outdoor_temperature", "Outdoor temperature (T4)", 107),
    _temp("discharge_temperature", "Discharge temperature (Tp)", 108),
    _temp("suction_temperature", "Suction temperature (Th)", 109),
    _temp("total_outlet_water_temperature", "Total outlet water temperature (T1)", 110),
    _temp(
        "zone2_water_temperature",
        "Zone 2 water temperature (Tw2)",
        111,
        enabled_fn=lambda c: c.has_zone2,
    ),
    _temp("refrigerant_liquid_temperature", "Refrigerant liquid temperature (T2)", 112),
    _temp("refrigerant_gas_temperature", "Refrigerant gas temperature (T2B)", 113),
    _temp(
        "room_temperature",
        "Room temperature (Ta)",
        114,
        enabled_fn=lambda c: c.has_room_thermostat,
    ),
    _temp(
        "dhw_tank_temperature",
        "DHW tank temperature (T5)",
        115,
        enabled_fn=lambda c: c.has_dhw,
    ),
    _temp(
        "buffer_tank_top_temperature",
        "Buffer tank top temperature (Tbt1)",
        120,
        extra_invalid=(NOT_FITTED_8, NOT_FITTED_16),
        enabled_fn=lambda c: c.has_buffer_tank,
    ),
    _temp(
        "buffer_tank_bottom_temperature",
        "Buffer tank bottom temperature (Tbt2)",
        121,
        extra_invalid=(NOT_FITTED_8, NOT_FITTED_16),
        enabled_fn=lambda c: c.has_buffer_tank,
    ),
    _temp("module_temperature", "Inverter module temperature (TF)", 135),
    _temp(
        "solar_temperature",
        "Solar panel temperature (Tsolar)",
        141,
        extra_invalid=(NOT_FITTED_8, NOT_FITTED_16),
        enabled_fn=lambda c: c.has_solar,
    ),
    _temp(
        "odu_pipe_temperature",
        "Outdoor unit pipe temperature (TL)",
        191,
        extra_invalid=(NOT_FITTED_16,),
        enabled_fn=lambda c: not c.legacy_protocol,  # always 0 on V4.1 units (no sensor)
    ),
    MideaSensorDescription(
        key="curve_target_zone1",
        name="Climate curve target zone 1",
        address=136,
        value_fn=_curve_target(136),
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:chart-line",
    ),
    MideaSensorDescription(
        key="curve_target_zone2",
        name="Climate curve target zone 2",
        address=137,
        value_fn=_curve_target(137),
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        icon="mdi:chart-line",
        enabled_fn=lambda c: c.has_zone2,
    ),
    MideaSensorDescription(
        key="second_phe_inlet_temperature",
        name="Second PHE inlet temperature (T9i)",
        address=193,
        extra_invalid=(0x7FFF,),
        signed=True,
        scale=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        precision=1,
    ),
    MideaSensorDescription(
        key="second_phe_outlet_temperature",
        name="Second PHE outlet temperature (T9o)",
        address=194,
        extra_invalid=(0x7FFF,),
        signed=True,
        scale=0.1,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        precision=1,
    ),
    MideaSensorDescription(
        key="delta_t",
        name="Water delta T",
        value_fn=_delta_t,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:delta",
        suggested_display_precision=1,
    ),
    # --- pressures and electrical -------------------------------------------
    MideaSensorDescription(
        key="high_pressure",
        name="High pressure (P1)",
        address=116,
        value_fn=lambda c: None if c.raw(116) is None else c.raw(116) * c.pressure_scale,
        native_unit_of_measurement=UnitOfPressure.KPA,
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    MideaSensorDescription(
        key="low_pressure",
        name="Low pressure (P2)",
        address=117,
        value_fn=lambda c: None if c.raw(117) is None else c.raw(117) * c.pressure_scale,
        enabled_fn=lambda c: not c.legacy_protocol,  # constant on V4.1 units (no sensor)
        native_unit_of_measurement=UnitOfPressure.KPA,
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    MideaSensorDescription(
        key="odu_current",
        name="Outdoor unit current",
        address=118,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    MideaSensorDescription(
        key="odu_voltage",
        name="Outdoor unit voltage",
        address=119,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    MideaSensorDescription(
        key="odu_power",
        name="Outdoor unit power",
        value_fn=_odu_power,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    MideaSensorDescription(
        key="dc_bus_current",
        name="DC bus current",
        address=133,
        scale=0.1,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        precision=1,
    ),
    MideaSensorDescription(
        key="dc_bus_voltage",
        name="DC bus voltage",
        address=134,
        scale=10,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
    ),
    MideaSensorDescription(
        key="odu_current_limit",
        name="Outdoor unit current limit code",
        address=139,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:current-ac",
    ),
    # --- hydraulics --------------------------------------------------------------
    MideaSensorDescription(
        key="water_flow",
        name="Water flow",
        address=138,
        scale=0.01,
        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        state_class=SensorStateClass.MEASUREMENT,
        precision=2,
        suggested_display_precision=2,
    ),
    MideaSensorDescription(
        key="pump_pwm",
        name="Circulation pump PWM",
        address=192,
        scale=0.1,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:pump",
        precision=1,
    ),
    _power("hydraulic_capacity", "Hydraulic module capacity", 140),
    # --- heating energy ------------------------------------------------------------
    _power("heating_capacity", "Heating capacity", 148),
    _power("heating_renewable_capacity", "Heating renewable capacity", 149),
    _power("heating_power", "Heating power consumption", 150),
    _ratio("heating_cop", "Heating COP", 151),
    MideaSensorDescription(
        key="heating_cop_filtered",
        name="Heating COP (filtered)",
        value_fn=_cop_filtered,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:chart-bell-curve-cumulative",
        suggested_display_precision=2,
    ),
    _ratio("heating_scop", "Heating cumulative efficiency (SCOP)", 164),
    _energy("energy_consumption", "Total energy consumption", 143, 144),
    _energy("heat_output", "Total heat output", 145, 146),
    _energy("system_heating_energy", "Cumulative system heating energy", 152, 153),
    _energy("system_renewable_heating_energy", "Cumulative system renewable heating energy", 154, 155),
    _energy("system_power_consumption", "Cumulative system power consumption", 156, 157),
    _energy("heating_energy", "Cumulative heating energy", 158, 159),
    _energy("heating_renewable_energy", "Cumulative heating renewable energy", 160, 161),
    _energy("heating_power_consumption", "Cumulative heating power consumption", 162, 163),
    # --- cooling energy -----------------------------------------------------------
    _power("cooling_capacity", "Cooling capacity", 179, enabled_fn=lambda c: c.cooling_enabled),
    _power("cooling_renewable_capacity", "Cooling renewable capacity", 180, enabled_fn=lambda c: c.cooling_enabled),
    _power("cooling_power", "Cooling power consumption", 181, enabled_fn=lambda c: c.cooling_enabled),
    _ratio("cooling_eer", "Cooling EER", 182, enabled_fn=lambda c: c.cooling_enabled),
    _ratio("cooling_seer", "Cooling cumulative efficiency (SEER)", 171, enabled_fn=lambda c: c.cooling_enabled),
    _energy("cooling_energy", "Cumulative cooling energy", 165, 166, enabled_fn=lambda c: c.cooling_enabled),
    _energy("cooling_renewable_energy", "Cumulative cooling renewable energy", 167, 168, enabled_fn=lambda c: c.cooling_enabled),
    _energy("cooling_power_consumption", "Cumulative cooling power consumption", 169, 170, enabled_fn=lambda c: c.cooling_enabled),
    # --- DHW energy ------------------------------------------------------------------
    _power("dhw_capacity", "DHW heating capacity", 183, enabled_fn=lambda c: c.has_dhw),
    _power("dhw_renewable_capacity", "DHW renewable capacity", 184, enabled_fn=lambda c: c.has_dhw),
    _power("dhw_power", "DHW power consumption", 185, enabled_fn=lambda c: c.has_dhw),
    _ratio("dhw_cop", "DHW COP", 186, enabled_fn=lambda c: c.has_dhw),
    _ratio("dhw_cumulative_cop", "DHW cumulative COP", 178, enabled_fn=lambda c: c.has_dhw),
    _energy("dhw_energy", "Cumulative DHW energy", 172, 173, enabled_fn=lambda c: c.has_dhw),
    _energy("dhw_renewable_energy", "Cumulative DHW renewable energy", 174, 175, enabled_fn=lambda c: c.has_dhw),
    _energy("dhw_power_consumption", "Cumulative DHW power consumption", 176, 177, enabled_fn=lambda c: c.has_dhw),
    # --- diagnostics -------------------------------------------------------------------
    MideaSensorDescription(
        key="compressor_hours",
        name="Compressor operating time",
        address=122,
        native_unit_of_measurement=UnitOfTime.HOURS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:timer-outline",
    ),
    _diag("unit_capacity", "Unit capacity", 123, unit=UnitOfPower.KILO_WATT, icon="mdi:lightning-bolt"),
    _diag("idu_software_version", "Hydraulic module software version", 130, icon="mdi:chip"),
    _diag("hmi_software_version", "Wired controller software version", 131, icon="mdi:chip"),
    MideaSensorDescription(
        key="protocol_version",
        name="Modbus protocol version",
        address=187,
        scale=0.1,
        precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:protocol",
    ),
    MideaSensorDescription(
        key="hydraulic_submodel",
        name="Hydraulic module type",
        address=190,
        device_class=SensorDeviceClass.ENUM,
        options=list(HYDRAULIC_SUBMODELS.values()),
        value_map=HYDRAULIC_SUBMODELS,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:water-boiler",
    ),
    MideaSensorDescription(
        key="error_code_2",
        name="Error code 2",
        address=REG_ERROR2,
        value_fn=lambda c: decode_error_code_2(c.raw(REG_ERROR2) or 0) or "OK",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:alert-circle-outline",
    ),
    _diag("slave_unit_status", "Slave unit status", 142, enabled=False, icon="mdi:server-network"),
    _diag("status_bits_1", "Status bits 1 (raw)", 128, enabled=False, icon="mdi:numeric"),
    _diag("load_output_bits", "Load output bits (raw)", 129, enabled=False, icon="mdi:numeric"),
    _diag("status_bits_2", "Status bits 2 (raw)", 189, enabled=False, icon="mdi:numeric"),
    _diag("status_bits_3", "Status bits 3 (raw)", 198, enabled=False, icon="mdi:numeric"),
    _diag("function_inquiry", "Function inquiry (raw)", 21, enabled=False, icon="mdi:numeric"),
    _diag("function_setting_raw", "Function setting (raw)", 5, enabled=False, icon="mdi:numeric"),
    _diag("parameter_setting_1_raw", "Parameter setting 1 (raw)", 210, enabled=False, icon="mdi:numeric"),
    _diag("parameter_setting_2_raw", "Parameter setting 2 (raw)", 211, enabled=False, icon="mdi:numeric"),
    # --- setpoint limits (read only) ----------------------------------------------------
    _diag("t1s_cooling_max_zone1", "Zone 1 cooling setpoint maximum", 201, byte="low", unit=UnitOfTemperature.CELSIUS, half_res=True, icon="mdi:thermometer-chevron-up"),
    _diag("t1s_cooling_min_zone1", "Zone 1 cooling setpoint minimum", 202, byte="low", unit=UnitOfTemperature.CELSIUS, half_res=True, icon="mdi:thermometer-chevron-down"),
    _diag("t1s_heating_max_zone1", "Zone 1 heating setpoint maximum", 203, byte="low", unit=UnitOfTemperature.CELSIUS, half_res=True, icon="mdi:thermometer-chevron-up"),
    _diag("t1s_heating_min_zone1", "Zone 1 heating setpoint minimum", 204, byte="low", unit=UnitOfTemperature.CELSIUS, half_res=True, icon="mdi:thermometer-chevron-down"),
    _diag("t1s_cooling_max_zone2", "Zone 2 cooling setpoint maximum", 201, byte="high", unit=UnitOfTemperature.CELSIUS, enabled=False, half_res=True, icon="mdi:thermometer-chevron-up"),
    _diag("t1s_cooling_min_zone2", "Zone 2 cooling setpoint minimum", 202, byte="high", unit=UnitOfTemperature.CELSIUS, enabled=False, half_res=True, icon="mdi:thermometer-chevron-down"),
    _diag("t1s_heating_max_zone2", "Zone 2 heating setpoint maximum", 203, byte="high", unit=UnitOfTemperature.CELSIUS, enabled=False, half_res=True, icon="mdi:thermometer-chevron-up"),
    _diag("t1s_heating_min_zone2", "Zone 2 heating setpoint minimum", 204, byte="high", unit=UnitOfTemperature.CELSIUS, enabled=False, half_res=True, icon="mdi:thermometer-chevron-down"),
    _diag("tas_max", "Room setpoint maximum", 205, scale=0.5, unit=UnitOfTemperature.CELSIUS, enabled=False, icon="mdi:thermometer-chevron-up"),
    _diag("tas_min", "Room setpoint minimum", 206, scale=0.5, unit=UnitOfTemperature.CELSIUS, enabled=False, icon="mdi:thermometer-chevron-down"),
    _diag("t5s_max", "DHW setpoint maximum", 207, unit=UnitOfTemperature.CELSIUS, enabled=False, icon="mdi:thermometer-chevron-up"),
    _diag("t5s_min", "DHW setpoint minimum", 208, unit=UnitOfTemperature.CELSIUS, enabled=False, icon="mdi:thermometer-chevron-down"),
    # --- undocumented parameter registers, exposed read-only for research -------------------
    *(
        _diag(f"register_{addr}", f"Register {addr} (undocumented)", addr, enabled=False, icon="mdi:help-circle-outline")
        for addr in (200, 214, 223, 228, 236, 239, 247, 248, 249, 253, 254)
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MideaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create the sensors."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [MideaSensor(coordinator, desc) for desc in SENSORS]
    entities.append(MideaLastErrorSensor(coordinator))
    async_add_entities(entities)


class MideaSensor(MideaEntity, SensorEntity):
    """A sensor decoded from the register cache."""

    entity_description: MideaSensorDescription

    @property
    def available(self) -> bool:
        desc = self.entity_description
        if not self.coordinator.last_update_success:
            return False
        if desc.pair is not None:
            return self.coordinator.u32(*desc.pair) is not None
        if desc.address is None:
            return True
        return self.coordinator.raw(desc.address) is not None

    @property
    def native_value(self) -> Any:
        desc = self.entity_description
        coordinator = self.coordinator
        if desc.value_fn is not None:
            return desc.value_fn(coordinator)
        if desc.pair is not None:
            raw = coordinator.u32(*desc.pair)
            if raw is None:
                return None
            return round(raw * desc.scale, desc.precision or 2)
        if desc.address is None:
            return None
        raw = coordinator.raw(desc.address)
        if raw is None:
            return None
        if desc.byte == "low":
            raw &= 0xFF
        elif desc.byte == "high":
            raw = (raw >> 8) & 0xFF
        if raw in desc.extra_invalid:
            return None
        if desc.half_res:
            return raw * coordinator.half_res_scale
        if desc.temp:
            return coordinator.decode_temperature(raw, desc.extra_invalid)
        if desc.value_map is not None:
            return desc.value_map.get(raw)
        if desc.signed and desc.byte is None:
            raw = to_signed(raw)
        if desc.scale == 1.0:
            return raw
        value = raw * desc.scale
        return round(value, desc.precision) if desc.precision is not None else value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        desc = self.entity_description
        attrs: dict[str, Any] = {}
        if desc.attr_fn is not None:
            attrs.update(desc.attr_fn(self.coordinator))
        if desc.value_map is not None and desc.address is not None:
            attrs["raw"] = self.coordinator.raw(desc.address)
        return attrs or None


class MideaLastErrorSensor(MideaEntity, RestoreEntity, SensorEntity):
    """Remember the last fault even after the controller has cleared it.

    Register 124 goes back to 0 as soon as the fault disappears, so a short
    fault that happened at night would otherwise only be visible in the
    recorder history. This sensor keeps the last non-zero code, when it was
    first seen and when it cleared, and survives Home Assistant restarts.
    """

    _attr_icon = "mdi:alert-circle-check-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: MideaCoordinator) -> None:
        super().__init__(
            coordinator, SensorEntityDescription(key="last_error", name="Last error")
        )
        self._text: str | None = None
        self._code: str | None = None
        self._raw: int | None = None
        self._since: str | None = None
        self._cleared: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state not in (None, "unknown", "unavailable"):
            self._text = last.state
            self._code = last.attributes.get("code")
            self._raw = last.attributes.get("raw")
            self._since = last.attributes.get("since")
            self._cleared = last.attributes.get("cleared")
        self._track()

    def _track(self) -> None:
        raw = self.coordinator.raw(REG_ERROR)
        if raw is None:
            return
        now = dt_util.utcnow().isoformat(timespec="seconds")
        if raw:
            if raw != self._raw or self._cleared is not None:
                self._raw = raw
                self._code = error_code(raw)
                self._text = error_text(raw)
                self._since = now
                self._cleared = None
        elif self._raw and self._cleared is None:
            self._cleared = now

    def _handle_coordinator_update(self) -> None:
        self._track()
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str | None:
        return self._text or "No error"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "code": self._code,
            "raw": self._raw,
            "since": self._since,
            "cleared": self._cleared,
            "active": bool(self._raw) and self._cleared is None,
        }
