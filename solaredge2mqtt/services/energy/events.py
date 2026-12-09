from solaredge2mqtt.core.mqtt.events import MQTTReceivedEvent, MQTTSubscribeEvent
from solaredge2mqtt.services.energy.inputs import PriceInput
from solaredge2mqtt.services.energy.models import HistoricEnergy
from solaredge2mqtt.services.events import ComponentEvent


class EnergyReadEvent(ComponentEvent[HistoricEnergy]):
    def __str__(self) -> str:
        return f"energy: {self.component.info.period}"


class PriceReceivedEvent(MQTTReceivedEvent[PriceInput]):
    MAX_PAYLOAD_SIZE = 32768


class PriceSubscribeEvent(
    MQTTSubscribeEvent[PriceReceivedEvent]
): ...  # pragma: no cover
