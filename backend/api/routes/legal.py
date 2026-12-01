"""
Legal API Routes — Real Gemini-powered legal analysis.
"""
from fastapi import APIRouter, HTTPException, BackgroundTasks, Request
from pydantic import BaseModel
from typing import Optional
from bson import ObjectId
from fastapi.responses import StreamingResponse
from database.models.property import Property
from database.models.legal_report import LegalReport
from services.legal_agent import LegalAgent
from services.pdf_generator import PDFGenerator
from api.dependencies.rate_limiter import limiter

router = APIRouter(prefix="/api/legal", tags=["Legal"])
legal_agent = LegalAgent()


class LegalAnalyzeRequest(BaseModel):
    property_id: str
    user_id: Optional[str] = None


def _is_report_valid(report: Optional[LegalReport]) -> bool:
    if not report:
        return False
    return bool(
        isinstance(report.rera, dict) and report.rera.get("status")
        and isinstance(report.encumbrance, dict) and report.encumbrance.get("status")
        and isinstance(report.property_tax, dict) and report.property_tax.get("status")
        and isinstance(report.builder_track_record, dict) and report.builder_track_record.get("status")
    )


async def _find_existing_report(prop_id: ObjectId) -> Optional[LegalReport]:
    return await LegalReport.find_one({"$or": [{"property.$id": prop_id}, {"property": prop_id}]})


@router.post("/analyze")
@limiter.limit("5/minute")
async def analyze_property_legal(request: Request, req: LegalAnalyzeRequest, background_tasks: BackgroundTasks):
    """Trigger legal analysis for a property. Returns immediately, runs in background."""
    if not ObjectId.is_valid(req.property_id):
        raise HTTPException(400, "Invalid property ID")

    prop = await Property.get(ObjectId(req.property_id))
    if not prop:
        raise HTTPException(404, "Property not found")

    existing = await _find_existing_report(prop.id)
    if _is_report_valid(existing):
        return {
            "status": "success",
            "message": "Legal report already exists",
            "report_id": str(existing.id),
        }

    # Run analysis in background
    async def _run_analysis():
        try:
            await legal_agent.analyze_property(prop, req.user_id, existing_report=existing)
        except Exception as e:
            print(f"[LegalRoute] Background analysis error: {e}")

    background_tasks.add_task(_run_analysis)

    return {
        "status": "in_progress",
        "message": "Legal analysis started. Check back in a few seconds.",
        "property_id": req.property_id,
    }


@router.get("/report/{property_id}")
async def get_legal_report(property_id: str, user_id: Optional[str] = None, refresh: bool = False):
    """Fetch the legal report for a property. Generates on-demand if missing or stale/empty."""
    if not ObjectId.is_valid(property_id):
        raise HTTPException(400, "Invalid property ID")

    prop = await Property.get(ObjectId(property_id))
    if not prop:
        raise HTTPException(404, "Property not found")

    report = await _find_existing_report(prop.id)

    if refresh or not _is_report_valid(report):
        try:
            report = await legal_agent.analyze_property(prop, user_id=user_id, existing_report=report)
        except Exception as e:
            raise HTTPException(500, f"Legal analysis failed: {str(e)}")

    # Build response
    return {
        "status": "success",
        "data": {
            "id": str(report.id),
            "property_id": property_id,
            "rera": report.rera,
            "encumbrance": report.encumbrance,
            "property_tax": report.property_tax,
            "builder_track_record": report.builder_track_record,
            "overall_risk": report.overall_risk,
            "summary": report.plain_english_summary,
            "generated_at": report.generated_at.isoformat() if report.generated_at else None,
            # Include property info for the frontend
            "property": {
                "bhk": prop.bhk,
                "locality": prop.locality,
                "city": prop.city,
                "address": prop.address,
                "price": prop.price,
                "apartment_name": prop.apartment_name,
            },
        },
    }

@router.get("/report/{property_id}/pdf")
async def get_legal_report_pdf(property_id: str):
    """Download the legal report as a PDF."""
    if not ObjectId.is_valid(property_id):
        raise HTTPException(400, "Invalid property ID")

    prop = await Property.get(ObjectId(property_id))
    if not prop:
        raise HTTPException(404, "Property not found")

    report = await LegalReport.find_one(LegalReport.property == prop.id)
    if not report:
        raise HTTPException(404, "Report not found")

    pdf_buffer = PDFGenerator.generate_legal_report_pdf(report, prop.title)
    
    return StreamingResponse(
        pdf_buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=Legal_Report_{property_id}.pdf"}
    )
