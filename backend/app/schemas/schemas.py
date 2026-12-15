from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from datetime import datetime
from typing import Annotated, Optional, List

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


# --- User Schemas ---
class UserBase(BaseModel):
    # Description updated for better API docs
    username: str = Field(..., description="User's nickname", examples=["VibeMaster"])


class UserCreate(UserBase):
    pass


class UserResponse(UserBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# --- Room Schemas ---
class RoomBase(BaseModel):
    name: str = Field(..., description="Title of the room", examples=["K-Pop Party"])


class RoomCreate(RoomBase):
    name: NonBlank = Field(description="Title of the room", examples=["K-Pop Party"])
    host_nickname: NonBlank = Field(..., description="Nickname of the host creating the room")


class RoomResponse(RoomBase):
    id: int
    room_code: str = Field(..., description="Unique 6-character code for invitation")
    host_id: int
    host_nickname: str = Field(..., description="Nickname of the host")
    created_at: datetime

    token: str = Field(..., description="JWT Access Token for the host")

    model_config = ConfigDict(from_attributes=True)


# [New] Response schema for fetching host nickname by room code
class RoomHostResponse(BaseModel):
    room_code: str = Field(..., description="The room code queried")
    host_nickname: str = Field(..., description="Nickname of the room host")
    host_id: int = Field(..., description="ID of the room host")
    room_name: str = Field(..., description="Name of the room")
    model_config = ConfigDict(from_attributes=True)


# --- Queue Item Schemas ---
class QueueCreate(BaseModel):
    title: str = Field(..., description="Song title", examples=["Shopper"])
    artist: str = Field(..., description="Artist name", examples=["IU"])
    music_url: str = Field(..., description="URL of the music")
    thumbnail_url: Optional[str] = Field(None, description="URL of the album cover")


class QueueResponse(QueueCreate):
    id: int
    room_id: int
    platform: str
    is_played: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# --- Chat Schemas ---
class ChatResponse(BaseModel):
    id: int
    room_id: int
    user_id: int
    username: str = Field(..., description="Sender's username")
    message: str = Field(..., description="Chat message content")
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# --- Participant Schemas ---
class RoomJoin(BaseModel):
    # Join by Room Code + Nickname
    room_code: str = Field(..., description="Room code to join")
    nickname: NonBlank = Field(..., description="User's nickname")


# [Updated] Update ParticipantResponse to include room details
class ParticipantResponse(BaseModel):
    id: int
    user_id: int
    room_id: int
    joined_at: datetime

    # New fields for frontend convenience
    room_name: str = Field(..., description="Name of the joined room")
    room_code: str = Field(..., description="Code of the joined room")
    host_nickname: str = Field(..., description="Nickname of the room host")
    nickname: str = Field(..., description="Nickname of the joining user")

    token: str = Field(..., description="JWT Access Token for the participant")
    model_config = ConfigDict(from_attributes=True)


class ParticipantInfo(BaseModel):
    user_id: int
    nickname: str
    joined_at: datetime

    model_config = ConfigDict(from_attributes=True)


class RoomDetailsResponse(BaseModel):
    room_id: int
    room_code: str
    name: str
    created_at: datetime

    host_id: int
    host_nickname: str

    participants: List[ParticipantInfo] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)