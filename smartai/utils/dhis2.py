from typing import List, Dict, Any

from smartai.utils.helpers import remove_empty_keys

def process_organisations(organisation_units: List[Dict]) -> Dict[str, Dict]:
    """Processes organisation units into a structured dictionary."""
    return {
        unit["id"]: {
            "subCounty": unit.get("parent", {}).get("name", ""),
            "district": unit.get("parent", {}).get("parent", {}).get("name", ""),
            "orgUnitName": unit["name"],
            **{f"level{i + 1}": v for i, v in enumerate(str(unit["path"]).split("/")[1:])},
        }
        for unit in organisation_units
    }

def flatten_instances(
    tracked_entity_instances: List[Dict[str, Any]],
    processed_units: Dict[str, Dict[str, Any]]
) -> Dict[str, List[Dict[str, Any]]]:
    """Flattens and processes tracked entity instances and enrollments."""
    instances = []
    calculated_events = []
    
    for tei in tracked_entity_instances:
        tracked_entity_instance = tei.get("trackedEntityInstance")
        org_unit = tei.get("orgUnit")
        attributes = tei.get("attributes", [])
        enrollments = tei.get("enrollments", [])
        inactive = tei.get("inactive")
        deleted = tei.get("deleted")
        relationships = tei.get("relationships", [])
        
        units = processed_units.get(org_unit, {})
        
        # Use a dictionary comprehension for better performance
        processed_attributes = {attr["attribute"]: attr["value"] for attr in attributes}
        
        # Use a dictionary comprehension for better performance
        all_relations = {
            rel.get("relationshipType"): rel.get("from", {}).get("trackedEntityInstance", {}).get("trackedEntityInstance")
            if rel.get("fromRel") != tracked_entity_instance else rel.get("toRel")
            for rel in relationships
            if rel.get("fromRel") and rel.get("toRel") and rel.get("relationshipType")
        }
        
        for enrollment in enrollments:
            # Use a dictionary comprehension for better performance
            enrollment_attributes = {attr["attribute"]: attr["value"] for attr in enrollment.get("attributes", [])}
            processed_attributes.update(enrollment_attributes)
            
            instance = {
                "trackedEntityInstance": tracked_entity_instance,
                "id": tracked_entity_instance,
                "orgUnit": org_unit,
                **processed_attributes,
                **all_relations,
                **units,
                "inactive": inactive,
                "deleted": deleted,
                "enrollmentDate": enrollment.get("enrollmentDate"),
                "incidentDate": enrollment.get("incidentDate"),
                "orgUnitName": enrollment.get("orgUnitName"),
                "program": enrollment.get("program"),
            }
            instances.append(remove_empty_keys(instance))
            
            for event in enrollment.get("events", []):
                if event.get("status") != "SCHEDULE" and event.get("eventDate"):
                    event_details = {
                        "id": event.get("event"),
                        "orgUnitName": enrollment.get("orgUnitName"),
                        "enrollmentDate": enrollment.get("enrollmentDate"),
                        "incidentDate": enrollment.get("incidentDate"),
                        "eventDate": event.get("eventDate"),
                        "deleted": event.get("deleted"),
                        "event": event.get("event"),
                        **units,
                        **{dv["dataElement"]: dv["value"] for dv in event.get("dataValues", [])},
                        **{k: v for k, v in event.items() if k not in ("dataValues", "status")},
                    }
                    calculated_events.append(remove_empty_keys(event_details))
    
    return {"calculatedEvents": calculated_events, "instances": instances}
