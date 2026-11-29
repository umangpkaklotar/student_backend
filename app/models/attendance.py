"""MongoDB document helpers for the attendance collection."""

from datetime import datetime, timezone
import re
from typing import Any, Dict, Optional
from bson import ObjectId


def serialize_attendance(
    record: Dict[str, Any],
    student: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Convert a MongoDB attendance document into an API-safe dictionary."""
    date_value = record.get("date")
    if isinstance(date_value, datetime):
        date_text = date_value.strftime("%Y-%m-%d")
    elif isinstance(date_value, str):
        date_text = date_value
        if re.fullmatch(r"\d{1,2}-[A-Za-z]{3}-\d{4}", date_text):
            try:
                date_text = datetime.strptime(date_text, "%d-%b-%Y").strftime("%Y-%m-%d")
            except ValueError:
                pass
    else:
        date_text = None
    class_value = record.get("class_type") or record.get("class_name") or record.get("class")
    marked_by = record.get("marked_by")
    result = {
        "id": str(record["_id"]),
        "student_id": str(record["student_id"]),
        "date": date_text,
        "class_type": str(class_value).lower() if class_value else None,
        "status": str(record.get("status", "")).lower(),
        "marked_by": str(marked_by) if marked_by is not None else None,
        "created_at": record["created_at"].isoformat()
        if isinstance(record.get("created_at"), datetime)
        else record.get("created_at"),
        "updated_at": record["updated_at"].isoformat()
        if isinstance(record.get("updated_at"), datetime)
        else record.get("updated_at"),
    }
    if student is not None:
        result["student_code"] = student.get("student_id")
        result["student_name"] = student.get("name")
    return result


def build_attendance_document(
    student_oid: ObjectId,
    date_str: str,
    class_type: str,
    status_val: str,
    marked_by: ObjectId,
) -> Dict[str, Any]:
    """Build an attendance document for insertion into MongoDB."""
    return {
        "student_id": student_oid,
        "date": date_str,
        "class_type": class_type.lower(),
        "status": status_val.lower(),
        "marked_by": marked_by,
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
