"""Attendance routes: read-only student endpoints and admin-only management endpoints."""

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.dependencies import (
    get_current_student_profile,
    parse_object_id,
    require_admin,
)
from app.database.collections import attendance_collection, students_collection
from app.models.attendance import serialize_attendance
from app.models.student import serialize_student
from app.schemas.attendance import (
    AttendanceBulkUpdate,
    AttendanceCreate,
    AttendanceUpdate,
)
from app.utils.helpers import (
    calculate_attendance_summary,
    current_month_str,
    recent_months,
    resolve_student,
    today_date_str,
    validate_date_str,
    validate_month_str,
)

router = APIRouter(tags=["Attendance"])


MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def normalize_attendance_date(value: Any) -> Optional[str]:
    """Normalize supported MongoDB date representations to YYYY-MM-DD."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if not isinstance(value, str):
        return None
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    match = re.fullmatch(r"(\d{1,2})[-/ ]([A-Za-z]{3})[-/ ](\d{4})", text)
    if match:
        month = MONTH_NAMES.get(match.group(2).lower())
        if month:
            return f"{int(match.group(3)):04d}-{month:02d}-{int(match.group(1)):02d}"
    match = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", text)
    if match:
        return f"{int(match.group(3)):04d}-{int(match.group(2)):02d}-{int(match.group(1)):02d}"
    if re.match(r"\d{4}-\d{2}-\d{2}T", text):
        return text[:10]
    return None


def normalize_attendance_class(value: Dict[str, Any]) -> str:
    raw = value.get("class_type") or value.get("class_name") or value.get("class")
    return str(raw).strip().lower() if raw else ""


# ==========================================
# Student Read-Only Endpoints
# ==========================================


@router.get("/api/student/attendance")
async def get_my_attendance(
    month: Optional[str] = Query(default=None, description="Month (1-12 or YYYY-MM)"),
    year: Optional[str] = Query(default=None, description="Year (YYYY)"),
    student: Dict[str, Any] = Depends(get_current_student_profile),
) -> Dict[str, Any]:
    """Return the authenticated student's own attendance records for their enrolled class."""
    server_today = today_date_str()
    active_class = student.get("class_type")
    if not active_class:
        return {
            "student": serialize_student(student),
            "enrolled_class": None,
            "records": [],
            "summary": calculate_attendance_summary([]),
            "server_today": server_today,
            "month": month.strip() if month and re.fullmatch(r"\d{4}-\d{2}", month.strip()) else current_month_str(),
        }

    query: Dict[str, Any] = {"student_id": student["_id"], "class_type": active_class}

    if month and re.fullmatch(r"\d{4}-\d{2}", month.strip()):
        valid_month = validate_month_str(month.strip())
        query["date"] = {"$regex": f"^{valid_month}-"}
    elif year or month:
        if year and not re.fullmatch(r"\d{4}", year.strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid year format. Expected YYYY.",
            )
        if month and not re.fullmatch(r"(0?[1-9]|1[0-2])", month.strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid month value. Expected 1-12 or YYYY-MM.",
            )

        if year and month:
            prefix = f"{year.strip()}-{int(month.strip()):02d}-"
            query["date"] = {"$regex": f"^{prefix}"}
        elif year:
            query["date"] = {"$regex": f"^{year.strip()}-"}
        elif month:
            mm = f"{int(month.strip()):02d}"
            query["date"] = {"$regex": f"^\\d{{4}}-{mm}-"}

    docs = (
        await attendance_collection()
        .find({"student_id": student["_id"], "$or": [
            {"class_type": active_class},
            {"class_name": active_class},
            {"class": active_class},
        ]})
        .to_list(length=1000)
    )
    docs = [
        doc for doc in docs
        if (normalized := normalize_attendance_date(doc.get("date")))
        and normalized <= server_today
    ]
    month_key = None
    if month and re.fullmatch(r"\d{4}-\d{2}", month.strip()):
        month_key = month.strip()
    elif year and month and re.fullmatch(r"\d{4}", year.strip()) and re.fullmatch(r"(0?[1-9]|1[0-2])", month.strip()):
        month_key = f"{year.strip()}-{int(month.strip()):02d}"
    if month_key:
        docs = [doc for doc in docs if normalize_attendance_date(doc.get("date")).startswith(f"{month_key}-")]
    docs.sort(key=lambda doc: normalize_attendance_date(doc.get("date")) or "", reverse=True)
    records = [serialize_attendance(doc, student) for doc in docs]
    summary = calculate_attendance_summary(docs)

    return {
        "student": serialize_student(student),
        "records": records,
        "summary": summary,
        "server_today": server_today,
        "month": month.strip() if month and re.fullmatch(r"\d{4}-\d{2}", month.strip()) else (
            f"{year.strip()}-{int(month.strip()):02d}" if year and month and re.fullmatch(r"\d{4}", year.strip()) and re.fullmatch(r"(0?[1-9]|1[0-2])", month.strip())
            else current_month_str()
        ),
    }


@router.get("/api/student/attendance/summary")
async def get_my_attendance_summary(
    student: Dict[str, Any] = Depends(get_current_student_profile),
) -> Dict[str, Any]:
    """Return attendance summary, current month stats, recent records, and 6-month trend."""
    cur_month = current_month_str()
    months_window = recent_months(6)
    active_class = student.get("class_type")

    if not active_class:
        return {
            "student": serialize_student(student),
            "enrolled_class": None,
            "current_month": cur_month,
            "overall": calculate_attendance_summary([]),
            "current_month_summary": calculate_attendance_summary([]),
            "recent_attendance": [],
            "monthly_trend": [
                {"month": m, "present": 0, "absent": 0, "percentage": 0}
                for m in months_window
            ],
        }

    all_docs = (
        await attendance_collection()
        .find({"student_id": student["_id"], "$or": [
            {"class_type": active_class},
            {"class_name": active_class},
            {"class": active_class},
        ]})
        .to_list(length=1000)
    )
    server_today = today_date_str()
    all_docs = [
        doc for doc in all_docs
        if normalize_attendance_date(doc.get("date"))
        and normalize_attendance_date(doc.get("date")) <= server_today
    ]
    all_docs.sort(key=lambda doc: normalize_attendance_date(doc.get("date")) or "", reverse=True)
    cur_month_docs = [
        doc for doc in all_docs
        if normalize_attendance_date(doc.get("date")).startswith(f"{cur_month}-")
    ]

    overall_summary = calculate_attendance_summary(all_docs)
    current_month_summary = calculate_attendance_summary(cur_month_docs)

    monthly_map: Dict[str, Dict[str, int]] = {
        m: {"present": 0, "absent": 0} for m in months_window
    }
    for rec in all_docs:
        m_key = (normalize_attendance_date(rec.get("date")) or "")[:7]
        if m_key in monthly_map:
            if rec["status"] == "present":
                monthly_map[m_key]["present"] += 1
            else:
                monthly_map[m_key]["absent"] += 1

    monthly_trend = []
    for m in months_window:
        p = monthly_map[m]["present"]
        a = monthly_map[m]["absent"]
        total = p + a
        monthly_trend.append(
            {
                "month": m,
                "present": p,
                "absent": a,
                "percentage": round((p / total) * 100, 1) if total > 0 else 0,
            }
        )

    return {
        "student": serialize_student(student),
        "current_month": cur_month,
        "overall": overall_summary,
        "current_month_summary": current_month_summary,
        "recent_attendance": [serialize_attendance(doc, student) for doc in all_docs[:5]],
        "monthly_trend": monthly_trend,
    }


# ==========================================
# Admin / Staff Endpoints (Protected)
# ==========================================


@router.post("/api/attendance", status_code=status.HTTP_201_CREATED)
async def mark_attendance(
    payload: AttendanceCreate,
    admin_user: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Save or update today's attendance in Normal Mode (Admin only)."""
    date_str = validate_date_str(payload.date)
    server_today = today_date_str()
    class_type = payload.class_type.lower()

    if payload.mode == "normal":
        if date_str != server_today:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Normal attendance can only be marked for today's date.",
            )
    else:
        if date_str > server_today:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Future attendance is not allowed.",
            )

    entries = list(payload.records or payload.attendance or [])
    if payload.student_id and payload.status:
        entries.append(
            type("Entry", (), {"student_id": payload.student_id, "status": payload.status})()
        )

    if not entries:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one attendance record is required.",
        )

    resolved_items: List[tuple[Dict[str, Any], str]] = []
    seen_oids: set[ObjectId] = set()
    for entry in entries:
        student = await resolve_student(entry.student_id)
        if student["class_type"] != class_type:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Student {student['student_id']} belongs to {student['class_type']} class.",
            )
        if student["_id"] in seen_oids:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Duplicate attendance entry in request for {student['student_id']}.",
            )
        seen_oids.add(student["_id"])
        resolved_items.append((student, entry.status.lower()))

    now_utc = datetime.now(timezone.utc)
    for student, status_val in resolved_items:
        await attendance_collection().update_one(
            {"student_id": student["_id"], "class_type": class_type, "date": date_str},
            {
                "$set": {
                    "class_type": class_type,
                    "status": status_val,
                    "marked_by": admin_user["_id"],
                    "updated_at": now_utc,
                },
                "$setOnInsert": {
                    "created_at": now_utc,
                },
            },
            upsert=True,
        )

    student_map = {student["_id"]: student for student, _ in resolved_items}
    saved_docs = await attendance_collection().find(
        {"student_id": {"$in": list(seen_oids)}, "date": date_str}
    ).to_list(length=len(seen_oids))

    return {
        "message": "Today's attendance saved successfully.",
        "date": date_str,
        "server_today": server_today,
        "records": [
            serialize_attendance(rec, student_map.get(rec["student_id"]))
            for rec in saved_docs
        ],
    }


async def _fetch_attendance_by_date_impl(
    date: str,
    class_type: Optional[str],
) -> Dict[str, Any]:
    valid_date = validate_date_str(date)
    server_today = today_date_str()
    if valid_date > server_today:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Future attendance is not allowed.",
        )

    normalized_class = class_type.lower() if class_type else None
    if normalized_class and normalized_class not in {"karate", "skating"}:
        raise HTTPException(status_code=400, detail="Invalid class type.")

    candidate_query: Dict[str, Any] = {
        "$or": [
            {"class_type": normalized_class},
            {"class_name": normalized_class},
            {"class": normalized_class},
        ]
    } if normalized_class else {
        "$or": [
            {"class_type": {"$in": ["karate", "skating"]}},
            {"class_name": {"$in": ["karate", "skating"]}},
            {"class": {"$in": ["karate", "skating"]}},
        ]
    }
    candidates = await attendance_collection().find(candidate_query).to_list(length=10000)
    docs = [
        doc for doc in candidates
        if normalize_attendance_date(doc.get("date")) == valid_date
        and (not normalized_class or normalize_attendance_class(doc) == normalized_class)
    ]
    student_oids = list({doc["student_id"] for doc in docs})
    student_map: Dict[ObjectId, Dict[str, Any]] = {}
    if student_oids:
        async for s_doc in students_collection().find({"_id": {"$in": student_oids}}):
            student_map[s_doc["_id"]] = s_doc

    return {
        "date": valid_date,
        "server_today": server_today,
        "class_type": class_type.lower() if class_type else None,
        "records": [
            serialize_attendance(doc, student_map.get(doc["student_id"])) for doc in docs
        ],
        "summary": calculate_attendance_summary(docs),
    }


@router.get("/api/attendance")
async def get_attendance_query(
    date: Optional[str] = Query(default=None),
    class_type: Optional[str] = Query(default=None),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Get attendance records by date and class_type (Admin only)."""
    target_date = date or today_date_str()
    return await _fetch_attendance_by_date_impl(target_date, class_type)


@router.get("/api/attendance/date/{date}")
async def get_attendance_by_date(
    date: str,
    class_type: Optional[str] = Query(default=None),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Get all attendance records for a specific date (Admin only)."""
    return await _fetch_attendance_by_date_impl(date, class_type)


@router.put("/api/attendance")
async def bulk_update_attendance(
    payload: AttendanceBulkUpdate,
    admin_user: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Update existing attendance records for a specific past or today date (Edit Mode, Admin only)."""
    date_str = validate_date_str(payload.date)
    server_today = today_date_str()
    if date_str > server_today:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Future attendance is not allowed.",
        )

    class_type = payload.class_type.lower()
    resolved_items: List[tuple[Dict[str, Any], str]] = []
    seen_oids: set[ObjectId] = set()
    for entry in payload.records:
        student = await resolve_student(entry.student_id)
        if student["class_type"] != class_type:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Student {student['student_id']} belongs to {student['class_type']} class.",
            )
        if student["_id"] in seen_oids:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Duplicate attendance entry in request for {student['student_id']}.",
            )
        seen_oids.add(student["_id"])
        resolved_items.append((student, entry.status.lower()))

    candidate_docs = await attendance_collection().find(
        {
            "student_id": {"$in": list(seen_oids)},
            "$or": [
                {"class_type": class_type},
                {"class_name": class_type},
                {"class": class_type},
            ],
        }
    ).to_list(length=len(seen_oids) * 4)
    existing_docs = [
        doc for doc in candidate_docs
        if normalize_attendance_date(doc.get("date")) == date_str
    ]

    if not existing_docs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No attendance record found for this date.",
        )

    existing_oids = {doc["student_id"] for doc in existing_docs}
    updated_oids: List[ObjectId] = []
    for student, status_val in resolved_items:
        if student["_id"] not in existing_oids:
            continue
        await attendance_collection().update_one(
            {
                "_id": next(doc["_id"] for doc in existing_docs if doc["student_id"] == student["_id"]),
            },
            {"$set": {
                "status": status_val,
                "marked_by": admin_user["_id"],
                "updated_at": datetime.now(timezone.utc),
                "class_type": class_type,
            }},
        )
        updated_oids.append(student["_id"])

    if not updated_oids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No attendance record found for this date.",
        )

    student_map = {student["_id"]: student for student, _ in resolved_items}
    updated_candidates = await attendance_collection().find(
        {"student_id": {"$in": updated_oids}}
    ).to_list(length=len(updated_oids) * 4)
    updated_docs = [
        doc for doc in updated_candidates
        if normalize_attendance_date(doc.get("date")) == date_str
    ]

    return {
        "message": "Attendance updated successfully.",
        "date": date_str,
        "server_today": server_today,
        "records": [
            serialize_attendance(doc, student_map.get(doc["student_id"]))
            for doc in updated_docs
        ],
    }


@router.get("/api/admin/attendance/calendar")
async def get_admin_attendance_calendar(
    student_id: str = Query(..., description="Student MongoDB ObjectId or STU-XXX code"),
    class_name: str = Query(..., alias="class_type"),
    month: Optional[str] = Query(default=None, description="Month YYYY-MM"),
    year: Optional[str] = Query(default=None, description="Year YYYY"),
    _: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Return one student's or all students' attendance for an exact month (Admin only)."""
    server_today = today_date_str()
    normalized_class = class_name.strip().lower()
    if normalized_class not in {"karate", "skating"}:
        raise HTTPException(status_code=400, detail="Invalid class type.")

    if month and re.fullmatch(r"\d{4}-\d{2}", month):
        selected_month = validate_month_str(month)
    elif year and month and re.fullmatch(r"\d{4}", year) and re.fullmatch(r"(0?[1-9]|1[0-2])", month):
        selected_month = f"{year}-{int(month):02d}"
    elif month and re.fullmatch(r"(0?[1-9]|1[0-2])", month):
        selected_month = f"{server_today[:4]}-{int(month):02d}"
    else:
        selected_month = server_today[:7]

    if selected_month > server_today[:7]:
        selected_month = server_today[:7]

    if student_id.strip().lower() in {"all", "all_students"}:
        student_filter: Dict[str, Any] = {}
        active_students: List[Dict[str, Any]] = []
        async for student_doc in students_collection().find({
            "class_type": normalized_class,
            "status": "active",
        }):
            active_students.append(student_doc)
        student_filter["student_id"] = {"$in": [doc["_id"] for doc in active_students]}
        student_map = {doc["_id"]: doc for doc in active_students}
        student_name = None
        student_code = None
    else:
        student = await resolve_student(student_id)
        if student.get("class_type") != normalized_class:
            raise HTTPException(status_code=400, detail="Student is not enrolled in the selected class.")
        student_filter = {"student_id": student["_id"]}
        student_map = {student["_id"]: student}
        student_name = student["name"]
        student_code = student["student_id"]

    candidates = await attendance_collection().find({
        **student_filter,
        "$or": [
            {"class_type": normalized_class},
            {"class_name": normalized_class},
            {"class": normalized_class},
        ],
    }).to_list(length=1000)
    docs = [
        doc for doc in candidates
        if normalize_attendance_date(doc.get("date"))
        and normalize_attendance_date(doc.get("date")).startswith(f"{selected_month}-")
        and normalize_attendance_date(doc.get("date")) <= server_today
    ]
    docs.sort(key=lambda doc: normalize_attendance_date(doc.get("date")) or "")

    present = sum(1 for doc in docs if doc.get("status") == "present")
    absent = sum(1 for doc in docs if doc.get("status") == "absent")
    total = present + absent

    return {
        "student_id": student_code if student_code else "all",
        "student_name": student_name,
        "class_name": normalized_class,
        "all_students": student_code is None,
        "month": selected_month,
        "server_today": server_today,
        "summary": {
            "total": total,
            "present": present,
            "absent": absent,
            "attendance_percentage": round((present / total) * 100, 2) if total else 0.0,
        },
        "attendance": [
            serialize_attendance(doc, student_map.get(doc["student_id"]))
            for doc in docs
        ],
    }


@router.put("/api/attendance/{attendance_id}")
async def update_attendance(
    attendance_id: str,
    payload: AttendanceUpdate,
    admin_user: Dict[str, Any] = Depends(require_admin),
) -> Dict[str, Any]:
    """Update an existing attendance record (Admin only)."""
    att_oid = parse_object_id(attendance_id, "attendance_id")
    existing = await attendance_collection().find_one({"_id": att_oid})
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attendance record not found.",
        )

    if existing.get("date", "") > today_date_str():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Future attendance is not allowed.",
        )

    await attendance_collection().update_one(
        {"_id": att_oid},
        {"$set": {"status": payload.status.lower(), "marked_by": admin_user["_id"]}},
    )
    updated = await attendance_collection().find_one({"_id": att_oid})
    student = await students_collection().find_one({"_id": updated["student_id"]})

    return {
        "message": "Attendance updated successfully.",
        "record": serialize_attendance(updated, student),
    }
