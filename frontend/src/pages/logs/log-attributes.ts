import { flattenAttributes, type AttributeRow } from "@/components/attribute-table";
import type { LogRecord } from "@/entities/log";

export function logAttributes(attributes: LogRecord["attributes"]) {
	const rows: AttributeRow[] = [];
	for (const [key, attribute] of Object.entries(attributes)) {
		// SDK attributes wrap each value separately. Keep legacy nested fields searchable.
		if (attribute && typeof attribute === "object" && "type" in attribute && typeof attribute.type === "string"
			&& "value" in attribute && Object.keys(attribute).length === 2) {
			rows.push({ key, value: attribute.value });
		} else {
			flattenAttributes(attribute, key, rows);
		}
	}
	return rows;
}
