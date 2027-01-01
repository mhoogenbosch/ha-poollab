"""Recognising a PoolLab by what it advertises."""

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

from .const import DEFAULT_NAME, NAME_2, SERVICE_UUID, SERVICE_UUID_2


def is_poollab(info: BluetoothServiceInfoBleak) -> bool:
    """Recognise the device in the same way as the matchers in the manifest."""
    return (
        SERVICE_UUID in info.service_uuids
        or SERVICE_UUID_2 in info.service_uuids
        or info.name.startswith(DEFAULT_NAME)
    )


def is_poollab_2(info: BluetoothServiceInfoBleak) -> bool:
    """Tell a PoolLab 2.0 from a 1.0."""
    if SERVICE_UUID in info.service_uuids:
        return False
    return SERVICE_UUID_2 in info.service_uuids or info.name.startswith(NAME_2)
