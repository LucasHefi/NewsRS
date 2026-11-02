"""Explicit, bounded transfer of versioned prompts; never contacts providers."""
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import PromptRevision, PromptTemplate
from newsrs.prompts import clean_text

router = APIRouter(prefix="/api/v1/prompts", tags=["prompt-transfer"])
MAX_BYTES = 512 * 1024
MAX_PROMPTS = 200
MAX_REVISIONS_PER_PROMPT = 100
MAX_TOTAL_REVISIONS = 1000


class TransferRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    instruction: str = Field(min_length=1, max_length=12000)
    _clean = field_validator("instruction")(clean_text)


class TransferPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=160)
    enabled: bool
    revisions: list[TransferRevision] = Field(min_length=1, max_length=MAX_REVISIONS_PER_PROMPT)
    _clean = field_validator("name")(clean_text)


class TransferBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    format: Literal["newsrs-prompts"]
    version: Literal[1]
    prompts: list[TransferPrompt] = Field(max_length=MAX_PROMPTS)

    @field_validator("version", mode="before")
    @classmethod
    def version_is_integer(cls, value):
        if type(value) is not int:
            raise ValueError("Neplatná verze.")
        return value


def _unique_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicitní pole.")
        result[key] = value
    return result


async def _parse(request: Request) -> TransferBundle:
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="Soubor je příliš velký; maximum je 512 KiB.")
    try:
        data = json.loads(chunks, object_pairs_hook=_unique_pairs,
                          parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("Neplatné číslo.")))
        bundle = TransferBundle.model_validate(data)
        if sum(len(item.revisions) for item in bundle.prompts) > MAX_TOTAL_REVISIONS:
            raise ValueError("Příliš mnoho verzí.")
        return bundle
    except (ValueError, TypeError, UnicodeError, RecursionError, ValidationError):
        raise HTTPException(status_code=422, detail="Soubor nemá platný formát NewsRS nebo překračuje limity.") from None


@router.post("/import-preview")
async def preview_transfer(request: Request):
    bundle = await _parse(request)
    return {"count": len(bundle.prompts), "total_revisions": sum(len(p.revisions) for p in bundle.prompts),
            "prompts": [{"name": p.name, "enabled": p.enabled, "revisions": len(p.revisions),
                         "current_instruction": p.revisions[-1].instruction} for p in bundle.prompts]}


@router.post("/import")
async def import_transfer(request: Request, session: Session = Depends(session_for_request)):
    bundle = await _parse(request)
    session.execute(text("BEGIN IMMEDIATE"))
    for item in bundle.prompts:
        template = PromptTemplate(name=item.name, enabled=item.enabled)
        session.add(template); session.flush()
        for sequence, revision in enumerate(item.revisions, 1):
            session.add(PromptRevision(template_id=template.id, sequence=sequence,
                                       instruction=revision.instruction, origin="imported"))
    session.commit()
    return {"added": len(bundle.prompts), "revisions": sum(len(p.revisions) for p in bundle.prompts)}


@router.get("/export")
def export_transfer(session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN"))
    templates = list(session.scalars(select(PromptTemplate).order_by(PromptTemplate.name, PromptTemplate.id)
                                     .limit(MAX_PROMPTS + 1)))
    if len(templates) > MAX_PROMPTS:
        raise HTTPException(status_code=409, detail="Knihovna je pro jeden export příliš velká.")
    total = 0
    prompts = []
    for template in templates:
        revisions = list(session.scalars(select(PromptRevision).where(PromptRevision.template_id == template.id)
                                         .order_by(PromptRevision.sequence).limit(MAX_REVISIONS_PER_PROMPT + 1)))
        total += len(revisions)
        if not revisions or len(revisions) > MAX_REVISIONS_PER_PROMPT or total > MAX_TOTAL_REVISIONS:
            raise HTTPException(status_code=409, detail="Knihovna má pro jeden export příliš mnoho verzí.")
        prompts.append({"name": template.name, "enabled": template.enabled,
                        "revisions": [{"instruction": revision.instruction} for revision in revisions]})
    data = json.dumps({"format": "newsrs-prompts", "version": 1, "prompts": prompts},
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=409, detail="Knihovna je pro jeden export příliš velká.")
    return Response(content=data, media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="newsrs-prompty.json"',
                             "X-Content-Type-Options": "nosniff"})
