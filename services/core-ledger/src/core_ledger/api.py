"""Ledger HTTP API. Nothing here posts to the ledger except through a proposal. Serve on 127.0.0.1 only."""
import hmac
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from core_ledger import ledger, models, read_api, workflow
from core_ledger.approvers import load_approvers
from core_ledger.db import DEFAULT_URL, session_factory
from core_ledger.policy.actions import FlagIn, ProposalIn

STATUS = {
    workflow.ProposalNotFound: 404,
    workflow.NotPending: 409,
    workflow.HashMismatch: 409,
    workflow.AlreadyDecided: 409,
    workflow.IdempotencyConflict: 409,
}
ProposalId = Path(gt=0, lt=2**31)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["approve", "decline"]
    action_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    comment: str = Field("", max_length=2000, pattern=r"^[^\x00]*$")


def _proposal(session, p: models.Proposal) -> dict:
    A = models.Approval
    approvals = session.scalars(select(A).where(A.proposal_id == p.id).order_by(A.id))
    fields = (
        "id", "proposer", "rationale", "evidence_ids", "action", "action_hash", "state",
        "required_approvals", "checks", "entry_id", "created_at",
    )
    shown = {f: getattr(p, f) for f in fields}
    if account := shown["action"].get("destination_account"):
        # Agents read proposals too, and only ever see the last four digits of an account.
        shown["action"] = shown["action"] | {"destination_account": "****" + account[-4:]}
    return shown | {
        "approvals": [{"approver": a.approver, "verdict": a.verdict, "comment": a.comment} for a in approvals]
    }


FLAGGABLE = (models.Invoice, models.Vendor, models.Document, models.BankTransaction)


def _flag(f: models.Flag) -> dict:
    return {field: getattr(f, field) for field in ("id", "record_id", "kind", "raised_by", "note", "at")}


def create_app(url: str, approvers: dict[str, str]) -> FastAPI:
    make = session_factory(url)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        make.kw["bind"].dispose()

    app = FastAPI(title="TesseraCore ledger", lifespan=lifespan)

    def get_session():
        with make() as session:
            yield session

    def approver(authorization: str = Header("")) -> str:
        """The name comes from the token, never from the request body."""
        scheme, _, token = authorization.partition(" ")
        if scheme == "Bearer":
            for name, expected in approvers.items():
                if hmac.compare_digest(token.encode(), expected.encode()):
                    return name
        raise HTTPException(401, "a valid approver token is required")

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, error: RequestValidationError):
        # Without the input: echoing a NaN back cannot be encoded and would turn this into a 500.
        detail = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in error.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.exception_handler(workflow.WorkflowError)
    async def refused(_request: Request, error: workflow.WorkflowError):
        return JSONResponse({"detail": f"{type(error).__name__}: {error}"}, status_code=STATUS[type(error)])

    @app.get("/me")
    def me(name: str = Depends(approver)):
        return {"name": name}

    @app.post("/proposals")
    def propose(data: ProposalIn, response: Response, session=Depends(get_session)):
        proposal, created = workflow.record_submission(session, data)
        response.status_code = 201 if created else 200
        return _proposal(session, proposal)

    @app.get("/proposals")
    def proposals(
        state: Literal["pending", "executed", "declined", "rejected"] | None = None,
        limit: int = Query(200, ge=1, le=500),
        session=Depends(get_session),
    ):
        query = select(models.Proposal).order_by(models.Proposal.id.desc()).limit(limit)
        if state:
            query = query.where(models.Proposal.state == state)
        return [_proposal(session, p) for p in session.scalars(query)]

    @app.get("/proposals/{proposal_id}")
    def proposal(proposal_id: int = ProposalId, session=Depends(get_session)):
        found = session.get(models.Proposal, proposal_id)
        if found is None:
            raise HTTPException(404, "proposal not found")
        return _proposal(session, found)

    @app.post("/proposals/{proposal_id}/decisions")
    def decide(body: DecisionIn, proposal_id: int = ProposalId, name: str = Depends(approver),
               session=Depends(get_session)):
        done = workflow.decide(session, proposal_id, name, body.verdict, body.action_hash, body.comment)
        return _proposal(session, done)

    @app.post("/flags")
    def raise_flag(data: FlagIn, response: Response, session=Depends(get_session)):
        """Anyone on this machine may warn. There is deliberately no route that takes a warning back."""
        if not any(session.get(model, data.record_id) for model in FLAGGABLE):
            raise HTTPException(404, "no record with that id")
        F = models.Flag
        same = select(F).where(F.record_id == data.record_id, F.kind == data.kind)
        if found := session.scalar(same):
            return _flag(found)
        flag = F(**data.model_dump())
        session.add(flag)
        try:
            session.commit()
        except IntegrityError:  # someone else raised it just now
            session.rollback()
            return _flag(session.scalar(same))
        response.status_code = 201
        return _flag(flag)

    @app.get("/flags")
    def flags(session=Depends(get_session)):
        return [_flag(f) for f in session.scalars(select(models.Flag).order_by(models.Flag.id))]

    @app.get("/accounts/{account_id}/balance")
    def balance(account_id: int = Path(gt=0, lt=2**31), session=Depends(get_session)):
        account = session.get(models.Account, account_id)
        if account is None:
            raise HTTPException(404, "account not found")
        return {
            "account_id": account_id,
            "balance_cents": ledger.account_balance(session, account_id),
            "currency": account.currency,
        }

    app.include_router(read_api.router(get_session))
    return app


def app() -> FastAPI:
    """uvicorn factory: `uvicorn core_ledger.api:app --factory`."""
    return create_app(DEFAULT_URL, load_approvers())
