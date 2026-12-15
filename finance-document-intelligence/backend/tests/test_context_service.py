"""AWS Context entity retrieval (search) and relationship retrieval (traverse), stubbed.

Every request is checked by Stubber against the real service model, so a malformed request fails here.
"""

import pytest

from app.aws.context_service import (
    MAX_SEARCH_PAGES, MAX_TRAVERSE_PAGES, SEARCH_PAGE_SIZE, ContextService, equal_filter, unwrap_properties, unwrap_value,
)
from app.utils.exceptions import AccessDenied, AwsCredentialsError
from tests.helpers import (
    CONTEXT_ID, NODE_NS, agent_context_response, make_clients, make_settings, ontology_response, search_item,
    search_response, stub, traverse_item, traverse_response,
)

SUPPLIER = NODE_NS + "SUPPLIER"
CONTRACT = NODE_NS + "CONTRACT"


@pytest.fixture()
def parts():
    settings = make_settings()
    clients = make_clients(settings)
    context_stub = stub(clients.context)
    return ContextService(clients, settings), context_stub


def search_params(node_type, token=None, query="supplier"):
    params = {
        "agentContextId": CONTEXT_ID,
        "query": query,
        "searchType": "AUTO",
        "maxResults": SEARCH_PAGE_SIZE,
        "filter": equal_filter("nodeType", node_type),
    }
    if token:
        params["nextToken"] = token
    return params


# =========================================================================== #
# Property unwrapping
# =========================================================================== #
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"stringValue": "x"}, "x"),
        ({"longValue": 5}, 5),
        ({"boolValue": False}, False),
        ({"doubleValue": 1.5}, 1.5),
        ({"stringListValue": ["a", "b"]}, ["a", "b"]),
        ({"somethingElse": 1}, {"somethingElse": 1}),  # not a typed union: left alone
        ({"stringValue": "x", "longValue": 1}, {"stringValue": "x", "longValue": 1}),  # ambiguous: left alone
        ("plain", "plain"),
        (None, None),
    ],
)
def test_typed_values_are_unwrapped(raw, expected):
    assert unwrap_value(raw) == expected


def test_properties_are_unwrapped_and_a_missing_map_is_empty():
    assert unwrap_properties({"name": {"stringValue": "A"}, "n": {"longValue": 3}}) == {"name": "A", "n": 3}
    assert unwrap_properties(None) == {} and unwrap_properties({}) == {}


# =========================================================================== #
# Agent context and ontology
# =========================================================================== #
def test_the_agent_context_is_read_by_id(parts):
    service, context_stub = parts
    context_stub.add_response("get_agent_context", agent_context_response(), {"agentContextId": CONTEXT_ID})
    result = service.get_agent_context()
    assert result["status"] == "ACTIVE" and result["id"] == CONTEXT_ID
    assert "ResponseMetadata" not in result  # transport details are not passed up


def test_ontology_node_types_come_from_the_mapped_ontologies(parts):
    service, context_stub = parts
    context_stub.add_response(
        "get_ontology", ontology_response([SUPPLIER, CONTRACT]),
        {"ontologyId": "arn:aws:context:us-east-1:111122223333:ontology/ont-test"},
    )
    types = service.ontology_node_types(agent_context_response())
    assert types == [SUPPLIER, CONTRACT]


def test_node_types_from_several_ontologies_are_merged_without_duplicates(parts):
    service, context_stub = parts
    context_stub.add_response("get_ontology", ontology_response([SUPPLIER, CONTRACT], "ont-1"))
    context_stub.add_response("get_ontology", ontology_response([CONTRACT, NODE_NS + "INVOICE"], "ont-2"))
    types = service.ontology_node_types(agent_context_response(ontology_ids=["ont-1", "ont-2"]))
    assert types == [SUPPLIER, CONTRACT, NODE_NS + "INVOICE"]


def test_an_ontology_without_a_template_contributes_no_types(parts):
    service, context_stub = parts
    context_stub.add_response("get_ontology", ontology_response(None))
    assert service.ontology_node_types(agent_context_response()) == []


def test_an_agent_context_without_connection_mappings_has_no_node_types(parts):
    service, _ = parts
    assert service.ontology_node_types(agent_context_response(ontology_ids=[])) == []


def test_the_same_ontology_mapped_twice_is_read_once(parts):
    service, context_stub = parts
    context_stub.add_response("get_ontology", ontology_response([SUPPLIER]))
    service.ontology_node_types(agent_context_response(ontology_ids=["same", "same"]))
    context_stub.assert_no_pending_responses()


# =========================================================================== #
# Entity retrieval: search
# =========================================================================== #
def test_a_single_page_search_returns_unwrapped_nodes(parts):
    service, context_stub = parts
    context_stub.add_response(
        "search_agent_context",
        search_response([search_item("supplier:1", SUPPLIER, name="Alpha Ltd"), search_item("supplier:2", SUPPLIER, name="Beta Ltd")]),
        search_params(SUPPLIER),
    )
    outcome = service.search_nodes_of_type(SUPPLIER, "supplier")
    assert [n.id for n in outcome.nodes] == ["supplier:1", "supplier:2"]
    assert outcome.nodes[0].properties == {"name": "Alpha Ltd", "nodeType": SUPPLIER}
    assert outcome.truncated is False


def test_paging_continues_through_sparse_pages_until_the_token_is_absent(parts):
    """Verified live: 9 items, then three empty pages that still carried a token, then a final page without one."""
    service, context_stub = parts
    context_stub.add_response("search_agent_context", search_response([search_item("supplier:1", SUPPLIER)], token="t1"), search_params(SUPPLIER))
    context_stub.add_response("search_agent_context", search_response([], token="t2"), search_params(SUPPLIER, "t1"))
    context_stub.add_response("search_agent_context", search_response([search_item("supplier:2", SUPPLIER)], token="t3"), search_params(SUPPLIER, "t2"))
    context_stub.add_response("search_agent_context", search_response([]), search_params(SUPPLIER, "t3"))
    outcome = service.search_nodes_of_type(SUPPLIER, "supplier")
    assert [n.id for n in outcome.nodes] == ["supplier:1", "supplier:2"]
    assert outcome.truncated is False
    context_stub.assert_no_pending_responses()


def test_an_empty_first_page_does_not_follow_its_token(parts):
    """Verified live: the service rejects the token of an empty first page with 'Invalid nextToken'."""
    service, context_stub = parts
    context_stub.add_response("search_agent_context", search_response([], token="rejected-by-the-service"), search_params(SUPPLIER))
    outcome = service.search_nodes_of_type(SUPPLIER, "supplier")
    assert outcome.nodes == [] and outcome.truncated is False
    context_stub.assert_no_pending_responses()  # no second request was queued, and none was made


def test_repeated_nodes_across_pages_are_returned_once(parts):
    service, context_stub = parts
    context_stub.add_response("search_agent_context", search_response([search_item("supplier:1", SUPPLIER)], token="t1"))
    context_stub.add_response("search_agent_context", search_response([search_item("supplier:1", SUPPLIER), search_item("supplier:2", SUPPLIER)]))
    assert [n.id for n in service.search_nodes_of_type(SUPPLIER, "supplier").nodes] == ["supplier:1", "supplier:2"]


def test_hitting_the_page_limit_is_reported_as_truncation(parts):
    service, context_stub = parts
    for page in range(MAX_SEARCH_PAGES):
        context_stub.add_response(
            "search_agent_context",
            search_response([search_item(f"supplier:{page}", SUPPLIER)], token=f"t{page}"),
        )
    outcome = service.search_nodes_of_type(SUPPLIER, "supplier")
    assert len(outcome.nodes) == MAX_SEARCH_PAGES and outcome.truncated is True


def test_a_search_with_no_properties_still_returns_the_node(parts):
    service, context_stub = parts
    context_stub.add_response("search_agent_context", search_response([{"nodeId": "x:1", "entityType": "NODE", "score": 0.1}]))
    node = service.search_nodes_of_type(SUPPLIER, "supplier").nodes[0]
    assert node.id == "x:1" and node.properties == {}


def test_search_errors_name_the_operation_and_the_missing_permission(parts):
    service, context_stub = parts
    context_stub.add_client_error(
        "search_agent_context", service_error_code="AccessDeniedException",
        service_message="User is not authorized to perform: context:SearchAgentContext on resource: arn:aws:context:x", http_status_code=403,
    )
    with pytest.raises(AccessDenied) as info:
        service.search_nodes_of_type(SUPPLIER, "supplier")
    assert info.value.details == {
        "operation": "SearchAgentContext", "aws_error_code": "AccessDeniedException", "missing_permission": "context:SearchAgentContext",
    }


def test_expired_credentials_are_a_credentials_error(parts):
    service, context_stub = parts
    context_stub.add_client_error("search_agent_context", service_error_code="ExpiredTokenException", service_message="expired", http_status_code=400)
    with pytest.raises(AwsCredentialsError):
        service.search_nodes_of_type(SUPPLIER, "supplier")


# =========================================================================== #
# Relationship retrieval: traverse
# =========================================================================== #
def traverse_params(node_id, token=None):
    params = {
        "agentContextId": CONTEXT_ID, "nodeId": node_id,
        "traversalStrategy": {"direction": "BOTH", "maxDepth": 1}, "maxResults": 200,
    }
    if token:
        params["nextToken"] = token
    return params


def test_traversal_returns_neighbours_and_edges_with_their_types(parts):
    service, context_stub = parts
    items = [
        traverse_item("document:a", "TEST::DOCUMENT", [("supplier:1", "document:a", "TEST::RELATED_TO")], name="a.pdf"),
        traverse_item("canonical:9", SUPPLIER, [("supplier:1", "canonical:9", "SAME_AS")]),
    ]
    context_stub.add_response("traverse_agent_context", traverse_response(items), traverse_params("supplier:1"))
    outcome = service.traverse("supplier:1")
    assert [n.id for n in outcome.neighbors] == ["document:a", "canonical:9"]
    assert outcome.neighbors[0].properties["name"] == "a.pdf"
    assert [(e.source, e.target, e.type) for e in outcome.edges] == [
        ("supplier:1", "document:a", "TEST::RELATED_TO"), ("supplier:1", "canonical:9", "SAME_AS"),
    ]
    assert outcome.edges[0].properties == {"edgeType": "TEST::RELATED_TO"}
    assert outcome.truncated is False


def test_an_edge_seen_twice_is_returned_once_but_a_different_type_between_the_same_nodes_is_kept(parts):
    service, context_stub = parts
    items = [
        traverse_item("a:2", None, [("a:1", "a:2", "T::HAS")]),
        traverse_item("a:3", None, [("a:1", "a:2", "T::HAS"), ("a:1", "a:3", "T::HAS")]),
        traverse_item("a:2", None, [("a:1", "a:2", "T::OTHER")]),
    ]
    context_stub.add_response("traverse_agent_context", traverse_response(items))
    outcome = service.traverse("a:1")
    assert sorted((e.source, e.target, e.type) for e in outcome.edges) == [
        ("a:1", "a:2", "T::HAS"), ("a:1", "a:2", "T::OTHER"), ("a:1", "a:3", "T::HAS"),
    ]
    assert [n.id for n in outcome.neighbors] == ["a:2", "a:3"]


def test_a_node_with_no_neighbours_gives_empty_results(parts):
    service, context_stub = parts
    context_stub.add_response("traverse_agent_context", traverse_response([]))
    outcome = service.traverse("lonely:1")
    assert outcome.neighbors == [] and outcome.edges == [] and outcome.truncated is False


def test_traversal_pages_are_followed(parts):
    service, context_stub = parts
    context_stub.add_response("traverse_agent_context", traverse_response([traverse_item("n:1", None, [("s", "n:1", "T::E")])], token="p2"), traverse_params("s"))
    context_stub.add_response("traverse_agent_context", traverse_response([traverse_item("n:2", None, [("s", "n:2", "T::E")])]), traverse_params("s", "p2"))
    outcome = service.traverse("s")
    assert [n.id for n in outcome.neighbors] == ["n:1", "n:2"] and outcome.truncated is False


def test_traversal_that_keeps_returning_tokens_is_reported_as_truncated(parts):
    service, context_stub = parts
    for page in range(MAX_TRAVERSE_PAGES):
        context_stub.add_response("traverse_agent_context", traverse_response([traverse_item(f"n:{page}", None, [])], token=f"p{page}"))
    outcome = service.traverse("s")
    assert len(outcome.neighbors) == MAX_TRAVERSE_PAGES and outcome.truncated is True


def test_an_edge_without_a_type_property_is_kept_with_a_null_type(parts):
    service, context_stub = parts
    item = {"nodeId": "n:1", "depth": 1, "properties": {}, "pathEdges": [{"edgeId": {"from": "s", "to": "n:1"}, "properties": {}}]}
    context_stub.add_response("traverse_agent_context", traverse_response([item]))
    edge = service.traverse("s").edges[0]
    assert (edge.source, edge.target, edge.type, edge.properties) == ("s", "n:1", None, {})


def test_traversal_errors_are_translated(parts):
    service, context_stub = parts
    context_stub.add_client_error("traverse_agent_context", service_error_code="InternalServerException", service_message="timed out", http_status_code=500)
    from app.utils.exceptions import AwsServiceUnavailable

    with pytest.raises(AwsServiceUnavailable) as info:
        service.traverse("s")
    assert info.value.details["operation"] == "TraverseAgentContext"



# =========================================================================== #
# Node type discovery (unfiltered searches)
# =========================================================================== #
def unfiltered_params(query, token=None):
    params = {"agentContextId": CONTEXT_ID, "query": query, "searchType": "AUTO", "maxResults": SEARCH_PAGE_SIZE}
    if token:
        params["nextToken"] = token
    return params


ONTOLOGY_PROPERTY = "AWS::CONTEXT::ONTOLOGY_PROPERTY"


def test_discovery_reads_node_types_from_unfiltered_searches_across_pages_and_queries(parts):
    service, context_stub = parts
    context_stub.add_response("search_agent_context", search_response([search_item("p:1", ONTOLOGY_PROPERTY), search_item("s:1", SUPPLIER)], token="t1"), unfiltered_params("q1"))
    context_stub.add_response("search_agent_context", search_response([search_item("p:2", ONTOLOGY_PROPERTY), search_item("c:1", CONTRACT)]), unfiltered_params("q1", "t1"))
    context_stub.add_response("search_agent_context", search_response([search_item("p:3", ONTOLOGY_PROPERTY)]), unfiltered_params("q2"))
    types, truncated = service.discover_node_types(("q1", "q2"))
    assert types == [ONTOLOGY_PROPERTY, SUPPLIER, CONTRACT]  # each type once, in the order first seen
    assert truncated is False
    context_stub.assert_no_pending_responses()


def test_discovery_with_no_results_returns_no_types_and_does_not_follow_an_empty_pages_token(parts):
    service, context_stub = parts
    context_stub.add_response("search_agent_context", search_response([], token="rejected"), unfiltered_params("q1"))
    assert service.discover_node_types(("q1",)) == ([], False)
    context_stub.assert_no_pending_responses()


def test_discovery_hitting_the_page_limit_is_reported_as_truncation(parts):
    service, context_stub = parts
    for page in range(MAX_SEARCH_PAGES):
        context_stub.add_response("search_agent_context", search_response([search_item(f"s:{page}", SUPPLIER)], token=f"t{page}"))
    types, truncated = service.discover_node_types(("q1",))
    assert types == [SUPPLIER] and truncated is True


def test_discovery_errors_are_translated(parts):
    service, context_stub = parts
    context_stub.add_client_error("search_agent_context", service_error_code="ExpiredTokenException", service_message="expired", http_status_code=400)
    with pytest.raises(AwsCredentialsError):
        service.discover_node_types(("q1",))
