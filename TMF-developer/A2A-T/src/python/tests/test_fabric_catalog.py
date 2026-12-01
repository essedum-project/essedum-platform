"""Unit tests for Fabric-T catalog (#66)."""

import pytest
from a2a_fabric.catalog import FabricCatalog
from a2a_fabric.server import FabricServer, FABRIC_CATALOG_URI


class TestCatalogCRUD:
    def test_resource_lifecycle(self):
        cat = FabricCatalog()
        rid = cat.add_resource({"name": "R1", "uri": "http://r1"})
        assert cat.get_resource(rid)["name"] == "R1"
        assert len(cat.list_resources()) == 1
        cat.remove_resource(rid)
        assert cat.get_resource(rid) is None

    def test_tool_lifecycle(self):
        cat = FabricCatalog()
        tid = cat.add_tool({"name": "T1"})
        assert cat.get_tool(tid)["name"] == "T1"
        assert len(cat.list_tools()) == 1
        cat.remove_tool(tid)
        assert cat.get_tool(tid) is None

    def test_llm_lifecycle(self):
        cat = FabricCatalog()
        mid = cat.add_llm({"modelName": "test-llm"})
        assert cat.get_llm(mid)["modelName"] == "test-llm"
        assert len(cat.list_llms()) == 1
        cat.remove_llm(mid)
        assert cat.get_llm(mid) is None

    def test_remove_nonexistent_raises(self):
        cat = FabricCatalog()
        with pytest.raises(KeyError):
            cat.remove_resource("nope")
        with pytest.raises(KeyError):
            cat.remove_tool("nope")
        with pytest.raises(KeyError):
            cat.remove_llm("nope")


class TestCatalogViaServer:
    def test_add_and_list_resources(self):
        server = FabricServer()
        headers = {"A2A-Extensions": FABRIC_CATALOG_URI}
        # Add
        resp = server.handle_message(headers, {"parts": [{"data": {"name": "R1"}, "metadata": {FABRIC_CATALOG_URI: {"operationType": "ADD_RESOURCE"}}}]})
        assert "resourceId" in resp["task"]["artifacts"][0]["parts"][0]["data"]
        # List
        resp = server.handle_message(headers, {"parts": [{"data": {}, "metadata": {FABRIC_CATALOG_URI: {"operationType": "LIST_RESOURCES"}}}]})
        resources = resp["task"]["artifacts"][0]["parts"][0]["data"]["resources"]
        assert len(resources) == 1

    def test_add_and_list_tools(self):
        server = FabricServer()
        headers = {"A2A-Extensions": FABRIC_CATALOG_URI}
        server.handle_message(headers, {"parts": [{"data": {"name": "T1"}, "metadata": {FABRIC_CATALOG_URI: {"operationType": "ADD_TOOL"}}}]})
        resp = server.handle_message(headers, {"parts": [{"data": {}, "metadata": {FABRIC_CATALOG_URI: {"operationType": "LIST_TOOLS"}}}]})
        assert len(resp["task"]["artifacts"][0]["parts"][0]["data"]["tools"]) == 1
