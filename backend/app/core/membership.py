from sqlalchemy.orm import Session

from app.models import models


def room_member(db: Session, room: models.Room, user_id: int) -> models.User | None:
    """Hosts do not have a RoomParticipant row."""
    users = db.query(models.User).filter_by(id=user_id)
    if user_id != room.host_id:
        users = users.join(models.RoomParticipant).filter(models.RoomParticipant.room_id == room.id)
    return users.first()
