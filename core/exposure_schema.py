"""JSON schema and field definitions for Exposure_Groups extraction."""
from __future__ import annotations

EXCEL_COLUMNS = [
    "Treatment_ID",
    "Study_ID",
    "Species",
    "Life_Stage",
    "Exposure_Route",
    "Polymer_Type",
    "Particle_Size_Value",
    "Particle_Size_Unit",
    "Particle_Shape",
    "Concentration_Value",
    "Concentration_Unit",
    "Exposure_Duration_Value",
    "Exposure_Duration_Unit",
    "Co_Exposure",
    "Co_Exposure_Details",
    "Notes",
]

CATALOG_FIELDS = {"Species", "Life_Stage"}
MODEL_FIELDS = [
    column for column in EXCEL_COLUMNS
    if column not in {"Treatment_ID", "Study_ID", *CATALOG_FIELDS}
]

# Internal scope-classification field used only by the extraction/audit pipeline.
# It is deliberately NOT an Exposure_Groups Excel column.
INTERNAL_MODEL_FIELDS = ["Exposure_Model", "Focal_Organism", "Focal_Organism_Class"]
EXTRACTION_FIELDS = MODEL_FIELDS + INTERNAL_MODEL_FIELDS
EXPOSURE_MODEL_VALUES = ["In vivo", "Ex vivo", "In vitro", "In silico", "Unclear"]
FOCAL_ORGANISM_CLASS_VALUES = ["Fish", "Non-fish", "Unclear"]

EVIDENCE_SCHEMA = {
    "type": "object",
    "properties": {
        "field": {"type": "string"},
        "quote": {"type": "string"},
        "page": {"type": "integer"},
    },
    "required": ["field", "quote", "page"],
}

GROUP_PROPERTIES = {field: {"type": "string"} for field in EXTRACTION_FIELDS}
GROUP_PROPERTIES["Exposure_Model"] = {
    "type": "string",
    "enum": EXPOSURE_MODEL_VALUES,
}
GROUP_PROPERTIES["Focal_Organism_Class"] = {
    "type": "string",
    "enum": FOCAL_ORGANISM_CLASS_VALUES,
}
GROUP_PROPERTIES["evidence"] = {
    "type": "array",
    "items": EVIDENCE_SCHEMA,
}

EXPOSURE_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "article_title": {"type": "string"},
        "exposure_groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": GROUP_PROPERTIES,
                "required": EXTRACTION_FIELDS + ["evidence"],
            },
        },
        "review_notes": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["article_title", "exposure_groups", "review_notes"],
}
