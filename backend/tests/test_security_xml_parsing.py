"""Bandit B314/B318 cleanup: unsafe XML parsing replaced with defusedxml.

Workflow import, marketplace template parsing and workflow export used stdlib
xml.etree/xml.dom parsers on uploaded content. A DOCTYPE with an entity
expansion ("billion laughs") or external entity must be rejected instead of
expanding.
"""
import pytest

from app.services.marketplace_service import MarketplaceService
from app.services.workflow_import_service import ImportResult, WorkflowImportService


BILLION_LAUGHS = """<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
  <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
]>
<Workflow name="&lol2;"/>
"""


def test_workflow_import_rejects_entity_expansion_xml():
    result = ImportResult()
    data = WorkflowImportService()._parse_xml(BILLION_LAUGHS, result)
    assert data == {}
    assert result.errors
    assert "Invalid XML" in result.errors[0]


def test_marketplace_graph_parser_rejects_entity_expansion_xml():
    with pytest.raises(ValueError, match="Invalid XML"):
        MarketplaceService()._parse_xml_for_graph(BILLION_LAUGHS)


def test_marketplace_audit_parser_rejects_entity_expansion_xml():
    with pytest.raises(ValueError, match="Invalid XML"):
        MarketplaceService()._parse_xml_for_audit(BILLION_LAUGHS)


def test_workflow_export_parser_uses_defusedxml_minidom():
    import app.services.workflow_export_service as mod
    assert mod.minidom.__name__.startswith("defusedxml")


def test_workflow_import_still_parses_plain_xml():
    result = ImportResult()
    data = WorkflowImportService()._parse_xml(
        '<WorkflowExport><Workflow name="Plain"/></WorkflowExport>', result
    )
    assert result.errors == []
    assert data["workflow"]["name"] == "Plain"
