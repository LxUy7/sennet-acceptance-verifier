#!/usr/bin/env python3
"""Data-type-aware selection of a SenNet source entry's literal value.

The only rule applied here is the one declared in the build-rules file:
a known data_type names the field that carries its data value. The display
term is kept separately and is never used as the selected value. Unknown
types are returned as unresolved, never silently treated as Nominal.

Applies to the human Source metadata.organ_donor_data[] and
metadata.living_donor_data[] facet arrays, which are structurally identical to
HuBMAP's donor facet arrays. Mouse Source metadata is a flat dict without facet
arrays, so it is handled outside this module.
"""
VALUE_SELECTION_RULE_ID = 'data-value-with-display-term-v2'
DISPLAY_TERM_FIELD = 'preferred_term'


def select_entry_value(entry, rules):
    """Return the explicit field selection for one source-metadata entry."""
    data_type = entry.get('data_type')
    selection = rules['value_selection']
    known = data_type in selection['fields']
    if known:
        value_field = selection['fields'][data_type]['value_field']
        value_present = value_field in entry
        value = entry.get(value_field)
    else:
        value_field = None
        value_present = False
        value = None
    return {
        'data_type': data_type,
        'known_data_type': known,
        'value_field': value_field,
        'value_present': value_present,
        'value': value,
        'value_is_blank': value_present and value in (None, ''),
        'display_term_field': DISPLAY_TERM_FIELD,
        'display_term': entry.get(DISPLAY_TERM_FIELD),
        'display_term_present': DISPLAY_TERM_FIELD in entry,
        'concept_code': entry.get('code'),
        'concept_id': entry.get('concept_id'),
        'vocabulary': entry.get('sab'),
        'rule_id': VALUE_SELECTION_RULE_ID,
    }


def decision_state(selected, has_representation_disagreement, literal_count):
    """Derive the decision state without letting display terms stand in for values."""
    if any(not item['known_data_type'] for item in selected):
        return 'unresolved_unknown_data_type'
    if has_representation_disagreement:
        return 'representation_disagreement_not_selected'
    choosable = literal_count == 1 and all(
        item['value_present'] and not item['value_is_blank'] for item in selected)
    return 'single_literal' if choosable else 'multiple_or_missing_literals_unresolved'
