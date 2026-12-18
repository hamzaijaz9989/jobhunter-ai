"""Profile Intelligence Agent.

Input : document_id
Output: extraction stats (added / duplicates / conflicts / dropped-ungrounded)
Steps : extract text -> LLM structured extraction (fallback: heuristics)
        -> grounding check against source text -> dedupe/conflict detection
        -> missing-information scan. Checkpoints after text extraction so an
        interrupted run does not re-parse the file.
Errors: unreadable file / unknown document -> permanent failure;
        LLM outage -> heuristic fallback, flagged as low-confidence.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from app.agents.base import Agent, AgentContext, PermanentError
from app.db import session_scope
from app.llm.router import LLMUnavailable
from sqlalchemy import select

from app.models import Document, ProfileItem
from app.services.documents import extract_text
from app.services.profile import heuristic_extract, ingest_items, llm_extract, refresh_missing_info


class ProfileIn(BaseModel):
    document_id: int


class ProfileOut(BaseModel):
    document_id: int
    method: str
    added: int
    duplicates: int
    conflicts: int
    ungrounded_dropped: int
    invalid: int
    missing_info_issues: int
    warnings: list[str] = []


class ProfileIntelligenceAgent(Agent):
    name = "profile_intelligence"
    title = "Profile Intelligence Agent"
    responsibility = ("Extracts facts from uploaded resumes/documents, grounds every fact in the source "
                      "text, consolidates duplicates, flags conflicts and missing information.")
    phase = 2
    input_model = ProfileIn
    output_model = ProfileOut

    def run(self, ctx: AgentContext, inp: ProfileIn) -> ProfileOut:  # type: ignore[override]
        warnings: list[str] = []
        with session_scope() as s:
            doc = s.get(Document, inp.document_id)
            if not doc:
                raise PermanentError(f"document {inp.document_id} not found")
            path, filename, text = Path(doc.stored_path), doc.filename, doc.extracted_text

        if not text or not ctx.checkpoint.get("text_done"):
            try:
                text, method = extract_text(path)
            except Exception as e:
                with session_scope() as s:
                    d = s.get(Document, inp.document_id)
                    d.extraction_status, d.error = "failed", str(e)
                raise PermanentError(f"cannot read {filename}: {e}") from e
            with session_scope() as s:
                d = s.get(Document, inp.document_id)
                d.extracted_text, d.extraction_method, d.extraction_status = text, method, "text_extracted"
            if method == "pypdf_low_text":
                warnings.append("Very little text found - PDF may be scanned. Upload a text-based PDF or DOCX.")
            ctx.save_checkpoint(text_done=True)
        ctx.log(f"text extracted from {filename} ({len(text)} chars)", agent=self.name)
        ctx.raise_if_stopping()

        try:
            items, method = llm_extract(text, filename)
        except (LLMUnavailable, ValueError) as e:
            items, method = heuristic_extract(text), "heuristic"
            warnings.append(f"AI extraction unavailable ({str(e)[:160]}); used conservative heuristics - "
                            "review and complete items manually.")
            ctx.log("LLM unavailable, heuristic extraction used", agent=self.name, level="warning")
        ctx.raise_if_stopping()

        with session_scope() as s:
            # Re-analysis: earlier UNVERIFIED suggestions from this document are replaced (kept as 'superseded').
            # Facts you verified or entered yourself are never touched.
            for old in s.scalars(select(ProfileItem).where(ProfileItem.source_document_id == inp.document_id,
                                                           ProfileItem.status == "proposed",
                                                           ProfileItem.origin == "extracted")):
                old.status = "superseded"
            s.flush()
            stats = ingest_items(s, items, text, inp.document_id)
            n_missing = refresh_missing_info(s)
            d = s.get(Document, inp.document_id)
            d.extraction_status, d.extraction_method = "analyzed", method
        if stats["ungrounded_dropped"]:
            warnings.append(f"{stats['ungrounded_dropped']} extracted item(s) dropped: not found verbatim in the document.")
        return ProfileOut(document_id=inp.document_id, method=method, missing_info_issues=n_missing,
                          warnings=warnings, **stats)

    def validate_output(self, out: ProfileOut) -> list[str]:  # type: ignore[override]
        return [] if out.added + out.duplicates + out.conflicts + out.ungrounded_dropped + out.invalid >= 0 else ["bad stats"]
