from typing import ClassVar, Generic, TypeVar, get_args, get_origin

from pydantic import BaseModel

from solaredge2mqtt.core.events.events import BaseEvent
from solaredge2mqtt.core.models import TBaseInputField
from solaredge2mqtt.core.mqtt.models import MAX_MQTT_PAYLOAD_SIZE


class MQTTPublishEvent(BaseEvent):
    AWAIT = True

    def __init__(
        self,
        topic: str,
        payload: str | int | float | BaseModel,
        retain: bool,
        qos: int = 0,
        topic_prefix: str | None = None,
        exclude_none: bool = False,
        suppress_connection_error: bool = False,
    ):
        self._topic: str = topic
        self._payload: str | int | float | BaseModel = payload
        self._retain: bool = retain
        self._qos: int = qos
        self._topic_prefix: str | None = topic_prefix
        self._exclude_none: bool = exclude_none
        self._suppress_connection_error: bool = suppress_connection_error

    @property
    def topic(self) -> str:
        return self._topic

    @property
    def payload(self) -> str | int | float | BaseModel:
        return self._payload

    @property
    def retain(self) -> bool:
        return self._retain

    @property
    def qos(self) -> int:
        return self._qos

    @property
    def topic_prefix(self) -> str | None:
        return self._topic_prefix

    @property
    def exclude_none(self) -> bool:
        return self._exclude_none

    @property
    def suppress_connection_error(self) -> bool:
        return self._suppress_connection_error


class MQTTReceivedEvent(Generic[TBaseInputField], BaseEvent):
    MAX_PAYLOAD_SIZE: ClassVar[int] = MAX_MQTT_PAYLOAD_SIZE
    _model_type: type[TBaseInputField]

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

        for base in getattr(cls, "__orig_bases__", []):
            origin = get_origin(base)
            if origin is MQTTReceivedEvent:
                args = get_args(base)
                if args:
                    cls._model_type = args[0]
                    return

        raise TypeError(
            f"{cls.__name__} must specify a generic input model "
            "for MQTTReceivedEvent[TBaseInputField]"
        )

    def __init__(self, topic: str, input: TBaseInputField):
        self._topic: str = topic
        self._input: TBaseInputField = input

    @property
    def topic(self) -> str:
        return self._topic

    @property
    def input(self) -> TBaseInputField:
        return self._input

    @classmethod
    def input_model(cls) -> type[TBaseInputField]:
        return cls._model_type


TMQTTReceivedEvent = TypeVar("TMQTTReceivedEvent", bound=MQTTReceivedEvent)


class MQTTSubscribeEvent(Generic[TMQTTReceivedEvent], BaseEvent):
    AWAIT = True
    _event_type: type[TMQTTReceivedEvent]

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

        for base in getattr(cls, "__orig_bases__", []):
            origin = get_origin(base)
            if origin is MQTTSubscribeEvent:
                args = get_args(base)
                if args:
                    cls._event_type = args[0]
                    return

        raise TypeError(
            f"{cls.__name__} must specify a generic received event "
            "for MQTTSubscribeEvent[TMQTTReceivedEvent]"
        )

    def __init__(self, topic: str, topic_prefix: str | None = None):
        self._topic: str = topic
        self._topic_prefix: str | None = topic_prefix

    @property
    def topic(self) -> str:
        return self._topic

    @property
    def topic_prefix(self) -> str | None:
        return self._topic_prefix

    @classmethod
    def event(cls) -> type[TMQTTReceivedEvent]:
        return cls._event_type
