"""Binary blobs and flow-controlled frame streams (16-streams-and-blobs.md, v0.3)."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import Field, model_validator

from bhms.protocol.types._base import (
    DeviceId, Digest, NonNegInt, PosInt, ServerId, Time, _KeyedResult, _Params, _Result, _text, _Wire,
)

StreamDelivery = Literal["inline-base64", "blob-ref", "ws-binary", "http-octet", "unix-shm"]
StreamDropPolicy = Literal["drop-oldest", "drop-newest", "block-producer"]


class BlobDescriptor(_Wire):
    blob_id: _text(128, 1)
    media_type: _text(128, 1)
    byte_length: NonNegInt
    digest: Digest
    created_at: Time
    expires_at: Optional[Time] = None


class BlobsWriteParams(_Params):
    target_device_id: DeviceId | None = None
    data_base64: str
    media_type: _text(128, 1)
    ttl_ms: Optional[PosInt] = None


class BlobsWriteResult(_Result):
    blob: BlobDescriptor


class BlobsReadParams(_Params):
    blob_id: _text(128, 1)
    offset: Optional[NonNegInt] = None
    length: Optional[NonNegInt] = None


class BlobsReadResult(_Result):
    blob: BlobDescriptor
    data_base64: str


class BlobsDeleteParams(_Params):
    blob_id: _text(128, 1)


class BlobsDeleteResult(_Result):
    deleted: bool


class StreamFrame(_Wire):
    direction: Literal["source", "sink", "duplex"] | None = None
    eos: bool | None = None
    stream_id: _text(128, 1)
    device_id: DeviceId
    source: _text(128, 1)
    sequence: NonNegInt
    acquired_at: Time
    media_type: _text(128, 1)
    byte_length: NonNegInt
    digest: Digest
    delivery: StreamDelivery
    data_base64: Optional[str] = None
    blob_id: Optional[str] = None
    shm_offset: Optional[NonNegInt] = None
    width: Optional[PosInt] = None
    height: Optional[PosInt] = None
    pts_ns: Optional[NonNegInt] = None
    metadata: Optional[dict[str, Any]] = None


class StreamDescriptor(_Wire):
    close_on_disconnect: bool | None = None
    lease_id: ServerId | None = None
    stream_id: _text(128, 1)
    device_id: DeviceId
    source: _text(128, 1)
    delivery: StreamDelivery
    drop_policy: StreamDropPolicy
    max_buffered: PosInt
    media_type: Optional[_text(128, 1)] = None
    direction: Optional[Literal["source", "sink", "duplex"]] = None


class StreamStats(_Wire):
    produced: NonNegInt
    delivered: NonNegInt
    dropped: NonNegInt
    buffered: NonNegInt
    closed: bool


class StreamsOpenParams(_Params):
    close_on_disconnect: bool | None = None
    direction: Literal["source", "sink", "duplex"] | None = None
    lease_id: ServerId | None = None
    on_lease_loss: str | None = None
    device_id: DeviceId
    source: _text(128, 1)
    delivery: Optional[StreamDelivery] = None
    max_buffered: Optional[PosInt] = None
    drop_policy: Optional[StreamDropPolicy] = None
    mime_type: Optional[_text(128, 1)] = None


class StreamsOpenResult(_Result):
    stream: StreamDescriptor


class StreamsPullParams(_Params):
    stream_id: _text(128, 1)
    max_frames: Optional[Annotated[int, Field(strict=True, ge=1, le=256)]] = None
    timeout_ms: Optional[NonNegInt] = None


class StreamsPullResult(_Result):
    frames: list[StreamFrame]
    dropped: NonNegInt
    closed: bool


class StreamsStatsParams(_Params):
    stream_id: _text(128, 1)


class StreamsStatsResult(_Result):
    stats: StreamStats


class StreamsCloseParams(_Params):
    stream_id: _text(128, 1) | None = None
    pipe_id: _text(128, 1) | None = None

    @model_validator(mode="after")
    def _one_id(self) -> StreamsCloseParams:
        if (self.stream_id is None) == (self.pipe_id is None):
            raise ValueError("give exactly one of streamId or pipeId")
        return self


class StreamsCloseResult(_Result):
    closed: bool


class StreamFrameNotificationParams(_Wire):
    meta: Optional[Any] = Field(None, alias="_meta")
    frame: StreamFrame


class StreamsPushParams(_Params):
    stream_id: _text(128, 1)
    data_base64: str | None = None
    blob_id: _text(128, 1) | None = None
    media_type: _text(128, 1) | None = None
    pts_ns: NonNegInt | None = None
    metadata: dict[str, Any] | None = None
    eos: bool | None = None

    @model_validator(mode="after")
    def _one_payload(self) -> StreamsPushParams:
        if (self.data_base64 is None) == (self.blob_id is None):
            raise ValueError("give exactly one of dataBase64 or blobId")
        return self


class StreamsPushResult(_KeyedResult):
    frame: StreamFrame
    credits_remaining: NonNegInt
    accepted: bool | None = None
    sequence: PosInt | None = None
    credits_available: NonNegInt | None = None


class StreamEndpoint(_Wire):
    device_id: DeviceId
    stream: _text(128, 1)


class StreamsPipeParams(_Params):
    source: StreamEndpoint
    sink: StreamEndpoint
    max_buffered: PosInt | None = None
    on_source_lost: str | None = None
    lease_id: ServerId | None = None


class StreamsPipeResult(_KeyedResult):
    pipe: dict[str, Any]
