from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import BigInteger, Date, JSON, select
from sqlalchemy.orm import Mapped, mapped_column

from app.store import Base


class TherapyEntry(Base):
    __tablename__ = "therapy_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    content: Mapped[dict] = mapped_column(JSON)


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_max_length=20000)

    @model_validator(mode="after")
    def require_content(self):
        if not any(value not in ("", None) for value in self.model_dump(exclude={"kind"}).values()):
            raise ValueError("Заполни хотя бы одно поле")
        return self


Score = Annotated[int, Field(strict=True, ge=0, le=100)]


class CBT(Fields):
    kind: Literal["cbt"]
    situation: str = ""
    obsession: str = ""
    before: Score | None = None
    impulse: str = ""
    thought: str = ""
    behavior: str = ""
    outcome: str = ""
    after: Score | None = None


class Stage(Fields):
    stage: str = ""
    situation: str = ""
    thoughts: str = ""
    emotions: str = ""
    reaction: str = ""
    evidence_for: str = ""
    evidence_against: str = ""


class SMER(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["smer"]
    stages: list[Stage] = Field(min_length=1)


class EntryInput(BaseModel):
    day: date
    content: CBT | SMER = Field(discriminator="kind")


def serialize(row):
    return {"id": row.id, "day": row.day, "content": row.content}


def therapy_router(sessions, user):
    router = APIRouter(prefix="/api/therapy")

    def owned(db, ident, uid):
        row = db.scalar(select(TherapyEntry).filter_by(id=ident, user_id=uid).with_for_update())
        if row is None:
            raise HTTPException(404, "Запись не найдена")
        return row

    @router.get("")
    def week(start: date, uid: int = Depends(user)):
        with sessions() as db:
            rows = db.scalars(select(TherapyEntry).where(
                TherapyEntry.user_id == uid, TherapyEntry.day >= start,
                TherapyEntry.day < start + timedelta(days=7)
            ).order_by(TherapyEntry.day, TherapyEntry.id))
            return [serialize(row) for row in rows]

    @router.post("", status_code=201)
    def create(data: EntryInput, uid: int = Depends(user)):
        with sessions.begin() as db:
            row = TherapyEntry(user_id=uid, day=data.day, content=data.content.model_dump())
            db.add(row)
            db.flush()
            return serialize(row)

    @router.put("/{ident}")
    def edit(ident: int, data: EntryInput, uid: int = Depends(user)):
        with sessions.begin() as db:
            row = owned(db, ident, uid)
            if row.content["kind"] != data.content.kind:
                raise HTTPException(422, "Нельзя менять вид дневника")
            row.day = data.day
            row.content = data.content.model_dump()
            return serialize(row)

    @router.delete("/{ident}", status_code=204)
    def remove(ident: int, uid: int = Depends(user)):
        with sessions.begin() as db:
            db.delete(owned(db, ident, uid))
        return Response(status_code=204)

    return router
