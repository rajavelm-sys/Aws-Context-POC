"""Graph building and response formatting (stubbed AWS Context; no AWS)."""

import pytest

from app.aws.context_service import ContextEdge, ContextNode, ContextService, SearchOutcome, TraverseOutcome
from app.dependencies import provide_graph_service
from app.services.graph_service import KB_DOCUMENT_NODE_TYPE, GraphService, short_label
from app.utils.cache import TTLCache
from app.utils.exceptions import AccessDenied, AwsCredentialsError, AwsServiceUnavailable
from tests.helpers import NODE_NS, app_with, make_clients, make_settings

SUPPLIER = NODE_NS + "SUPPLIER"
CONTRACT = NODE_NS + "CONTRACT"
INVOICE = NODE_NS + "INVOICE"
PAYMENT_POLICY = NODE_NS + "PAYMENT_POLICY"


class FakeContext:
    """A ContextService stand-in with scripted data. Subclassing is unnecessary: GraphService only calls these methods."""

    agent_context_id = "ac-test-context"

    def __init__(self, ontology_types, nodes_by_type, neighbours=None, *, status="ACTIVE", search_errors=None, traverse_errors=None, truncated_types=(), discovered=(), discovery_error=None):
        self.ontology_types = ontology_types
        self.nodes_by_type = nodes_by_type
        self.neighbours = neighbours or {}
        self.status = status
        self.search_errors = search_errors or {}
        self.traverse_errors = traverse_errors or {}
        self.truncated_types = set(truncated_types)
        self.searched: list[tuple[str, str]] = []
        self.traversed: list[str] = []
        self.discovered = list(discovered)
        self.discovery_error = discovery_error

    def get_agent_context(self):
        return {"id": self.agent_context_id, "status": self.status}

    def ontology_node_types(self, _):
        return list(self.ontology_types)

    def discover_node_types(self):
        if self.discovery_error:
            raise self.discovery_error
        return list(self.discovered), False

    def search_nodes_of_type(self, node_type, query):
        self.searched.append((node_type, query))
        if node_type in self.search_errors:
            raise self.search_errors[node_type]
        nodes = [ContextNode(id=i, properties={"nodeType": node_type, **p}) for i, p in self.nodes_by_type.get(node_type, [])]
        return SearchOutcome(nodes=nodes, truncated=node_type in self.truncated_types)

    def traverse(self, node_id):
        self.traversed.append(node_id)
        if node_id in self.traverse_errors:
            raise self.traverse_errors[node_id]
        return self.neighbours.get(node_id, TraverseOutcome())


def neighbour(node_id, node_type, **props):
    return ContextNode(id=node_id, properties={"nodeType": node_type, **props})


def edge(source, target, edge_type, **props):
    return ContextEdge(source=source, target=target, type=edge_type, properties={"edgeType": edge_type, **props})


def sample_context(**kwargs):
    nodes = {
        SUPPLIER: [("supplier:a", {"name": "Alpha Ltd"}), ("supplier:b", {"name": "Alpha Ltd Pvt"})],
        CONTRACT: [("contract:1", {"name": "Service Agreement"})],
        KB_DOCUMENT_NODE_TYPE: [("document:inv", {"name": "INV-A.pdf"})],
    }
    neighbours = {
        "supplier:a": TraverseOutcome(
            neighbors=[neighbour("document:inv", KB_DOCUMENT_NODE_TYPE, name="INV-A.pdf"), neighbour("canonical:1", SUPPLIER, name="Alpha")],
            edges=[edge("supplier:a", "document:inv", "TEST::RELATED_TO"), edge("supplier:a", "canonical:1", "SAME_AS")],
        ),
        "supplier:b": TraverseOutcome(neighbors=[neighbour("canonical:1", SUPPLIER)], edges=[edge("supplier:b", "canonical:1", "SAME_AS")]),
        "contract:1": TraverseOutcome(neighbors=[neighbour("document:inv", KB_DOCUMENT_NODE_TYPE)], edges=[edge("contract:1", "document:inv", "TEST::RELATED_TO")]),
        "document:inv": TraverseOutcome(
            neighbors=[neighbour("supplier:a", SUPPLIER), neighbour("contract:1", CONTRACT)],
            edges=[edge("supplier:a", "document:inv", "TEST::RELATED_TO"), edge("contract:1", "document:inv", "TEST::RELATED_TO")],
        ),
    }
    return FakeContext([SUPPLIER, CONTRACT, INVOICE, PAYMENT_POLICY], nodes, neighbours, **kwargs)


# =========================================================================== #
# Labels
# =========================================================================== #
@pytest.mark.parametrize(
    ("raw", "label"),
    [
        (NODE_NS + "PAYMENT_POLICY", "Payment Policy"),
        (NODE_NS + "SUPPLIER", "Supplier"),
        ("AWS::BEDROCK_KNOWLEDGE_BASE::DOCUMENT", "Document"),
        ("AWS::CONTEXT::API", "API"),
        ("AWS::CONTEXT::RELATED_TO", "Related To"),
        ("SAME_AS", "Same As"),
        ("CUSTOM::NS::E::HAS_INVOICE", "Has Invoice"),
        ("plain", "Plain"),
        ("", None),
        (None, None),
    ],
)
def test_readable_labels(raw, label):
    assert short_label(raw) == label


# =========================================================================== #
# Entities (nodes)
# =========================================================================== #
def test_every_ontology_type_and_the_document_type_are_searched_once():
    context = sample_context()
    GraphService(context).get_graph()
    assert sorted(t for t, _ in context.searched) == sorted([SUPPLIER, CONTRACT, INVOICE, PAYMENT_POLICY, KB_DOCUMENT_NODE_TYPE])
    assert dict(context.searched)[PAYMENT_POLICY] == "payment policy"  # the query is the readable type name


def test_the_response_names_the_ontology_the_agent_context_is_mapped_to():
    from app.services.graph_service import ontologies_of

    enterprise = "arn:aws:context:us-east-1::ontology/enterprise"
    custom = "arn:aws:context:us-east-1:111122223333:ontology/ont-abc"
    context = {"connectionMappings": [{"ontologyMappings": [{"ontologyId": enterprise}, {"ontologyId": enterprise}]}, {"ontologyMappings": [{"ontologyId": custom}]}]}
    assert [(o.id, o.arn) for o in ontologies_of(context)] == [("enterprise", enterprise), ("ont-abc", custom)]  # each once, as AWS lists them
    assert ontologies_of({}) == [] and ontologies_of({"connectionMappings": [None, {}]}) == []
    assert GraphService(sample_context()).get_graph().ontologies == []  # no mapping reported: nothing is claimed


def test_nodes_carry_id_name_type_and_all_available_properties():
    graph = GraphService(sample_context()).get_graph()
    alpha = next(n for n in graph.nodes if n.id == "supplier:a")
    assert (alpha.name, alpha.type, alpha.type_label) == ("Alpha Ltd", SUPPLIER, "Supplier")
    assert alpha.properties == {"nodeType": SUPPLIER, "name": "Alpha Ltd"}


def test_neighbours_found_only_by_traversal_are_included_as_returned():
    graph = GraphService(sample_context()).get_graph()
    canonical = next(n for n in graph.nodes if n.id == "canonical:1")
    assert canonical.type_label == "Supplier" and canonical.name == "Alpha"
    assert len(graph.nodes) == 5  # 2 suppliers + contract + document from search, plus canonical:1 from traversal


def test_a_node_without_a_name_or_type_is_still_returned_with_nulls():
    context = FakeContext([SUPPLIER], {SUPPLIER: [("supplier:x", {})]})
    context.nodes_by_type[SUPPLIER][0][1]["nodeType"] = None  # no usable type
    node = GraphService(context).get_graph().nodes[0]
    assert node.name is None and node.type is None and node.type_label is None


def test_duplicate_looking_entities_are_not_merged():
    graph = GraphService(sample_context()).get_graph()
    names = [n.name for n in graph.nodes if n.type_label == "Supplier"]
    assert "Alpha Ltd" in names and "Alpha Ltd Pvt" in names  # two entities AWS returned, both kept


def test_nodes_are_sorted_for_stable_output():
    graph = GraphService(sample_context()).get_graph()
    keys = [((n.type_label or ""), (n.name or "").lower(), n.id) for n in graph.nodes]
    assert keys == sorted(keys)
    assert [n.id for n in graph.nodes] == [
        "contract:1", "document:inv", "canonical:1", "supplier:a", "supplier:b",
    ]  # Contract, Document, then Suppliers by name: Alpha, Alpha Ltd, Alpha Ltd Pvt


# =========================================================================== #
# Counts and notes
# =========================================================================== #
def test_every_ontology_type_is_counted_with_zero_for_types_without_entities():
    graph = GraphService(sample_context()).get_graph()
    assert graph.node_type_counts == {"Contract": 1, "Document": 1, "Invoice": 0, "Payment Policy": 0, "Supplier": 3}


def test_empty_ontology_types_are_called_out_in_the_notes():
    graph = GraphService(sample_context()).get_graph()
    assert any("No entities were extracted for 2 of 4 ontology node types: Invoice, Payment Policy." in n for n in graph.notes)


def test_no_note_about_empty_types_when_every_type_has_entities():
    context = FakeContext([SUPPLIER], {SUPPLIER: [("supplier:a", {"name": "A"})]})
    graph = GraphService(context).get_graph()
    assert graph.node_type_counts == {"Supplier": 1} and graph.notes == []


def test_a_type_whose_search_failed_is_not_reported_as_having_zero_entities():
    context = sample_context(search_errors={INVOICE: AwsServiceUnavailable("boom")})
    graph = GraphService(context).get_graph()
    assert "Invoice" not in graph.node_type_counts  # unknown, so not 0
    assert graph.node_type_counts["Payment Policy"] == 0  # searched fine and really empty
    assert graph.complete is False
    assert any("could not be searched: Invoice" in n for n in graph.notes)
    empty_notes = [n for n in graph.notes if n.startswith("No entities were extracted")]
    assert empty_notes == ["No entities were extracted for 1 of 3 ontology node types that could be searched: Payment Policy."]


def test_nodes_of_a_type_whose_search_failed_are_still_returned_and_counted_as_returned():
    # contract:1 is still reached by traversing from the document, so it is part of the graph.
    context = sample_context(search_errors={CONTRACT: AwsServiceUnavailable("boom")})
    graph = GraphService(context).get_graph()
    assert any(n.id == "contract:1" for n in graph.nodes)
    assert graph.node_type_counts["Contract"] == 1  # what was returned: a lower bound, see `complete`
    assert not any(n.startswith("No entities were extracted") and "Contract" in n for n in graph.notes)
    assert graph.complete is False


def test_an_empty_graph_says_so():
    graph = GraphService(FakeContext([SUPPLIER], {})).get_graph()
    assert graph.nodes == [] and graph.edges == [] and graph.node_type_counts == {"Supplier": 0}
    assert any("returned no nodes" in n for n in graph.notes)
    assert graph.complete is True  # nothing failed: the graph really is empty


# =========================================================================== #
# Relationships (edges)
# =========================================================================== #
def test_edges_have_a_composite_id_source_target_and_type():
    graph = GraphService(sample_context()).get_graph()
    related = next(e for e in graph.edges if e.source == "supplier:a" and e.target == "document:inv")
    assert related.id == "supplier:a|document:inv|TEST::RELATED_TO"
    assert (related.type, related.type_label) == ("TEST::RELATED_TO", "Related To")
    assert related.properties == {}  # the type is exposed as `type`, not duplicated in properties


def test_edges_seen_from_both_ends_are_returned_once():
    """supplier:a -> document:inv is reported by supplier:a and again by document:inv; it must appear once."""
    graph = GraphService(sample_context()).get_graph()
    keys = [(e.source, e.target, e.type) for e in graph.edges]
    assert len(keys) == len(set(keys)) == 4
    assert sorted(e.type_label for e in graph.edges) == ["Related To", "Related To", "Same As", "Same As"]


def test_only_edges_that_aws_returned_exist_and_none_are_invented():
    graph = GraphService(sample_context()).get_graph()
    assert {(e.source, e.target, e.type) for e in graph.edges} == {
        ("supplier:a", "document:inv", "TEST::RELATED_TO"),
        ("supplier:a", "canonical:1", "SAME_AS"),
        ("supplier:b", "canonical:1", "SAME_AS"),
        ("contract:1", "document:inv", "TEST::RELATED_TO"),
    }


def test_two_edge_types_between_the_same_nodes_are_kept_apart():
    context = FakeContext(
        [SUPPLIER], {SUPPLIER: [("a:1", {}), ("a:2", {})]},
        {"a:1": TraverseOutcome(neighbors=[neighbour("a:2", SUPPLIER)], edges=[edge("a:1", "a:2", "T::HAS"), edge("a:1", "a:2", "T::LINKS")])},
    )
    graph = GraphService(context).get_graph()
    assert sorted(e.id for e in graph.edges) == ["a:1|a:2|T::HAS", "a:1|a:2|T::LINKS"]


def test_extra_edge_properties_are_passed_through():
    context = FakeContext([SUPPLIER], {SUPPLIER: [("a:1", {})]}, {"a:1": TraverseOutcome(neighbors=[neighbour("a:2", SUPPLIER)], edges=[edge("a:1", "a:2", "T::HAS", weight=0.5)])})
    assert GraphService(context).get_graph().edges[0].properties == {"weight": 0.5}


def test_every_node_is_traversed_once():  # a node found by search or by a previous round
    context = sample_context()
    GraphService(context).get_graph()
    assert sorted(context.traversed) == ["canonical:1", "contract:1", "document:inv", "supplier:a", "supplier:b"]  # searched nodes, then the new neighbour, each once


# =========================================================================== #
# Limits and failures
# =========================================================================== #
def test_a_search_that_hit_its_limit_marks_the_graph_truncated_and_incomplete():
    graph = GraphService(sample_context(truncated_types=[SUPPLIER])).get_graph()
    assert graph.truncated is True and graph.complete is False
    assert any("hit a result limit" in n for n in graph.notes)


def test_a_failed_traversal_is_reported_and_the_rest_of_the_graph_is_kept():
    context = sample_context(traverse_errors={"contract:1": AwsServiceUnavailable("timed out")})
    graph = GraphService(context).get_graph()
    assert graph.complete is False and graph.truncated is False
    assert any("Relationships could not be read for 1 of 5 nodes." in n for n in graph.notes)
    assert any(n.id == "supplier:a" for n in graph.nodes) and graph.edges  # partial data is still returned


def test_a_failed_type_search_is_reported_and_other_types_are_kept():
    context = sample_context(search_errors={CONTRACT: AwsServiceUnavailable("boom")})
    graph = GraphService(context).get_graph()
    assert graph.complete is False
    assert any("could not be searched: Contract" in n for n in graph.notes)
    assert any(n.type_label == "Supplier" for n in graph.nodes)


def test_when_nothing_can_be_read_the_aws_error_is_raised_not_an_empty_graph():
    denied = AccessDenied("no", details={"operation": "SearchAgentContext"})
    context = FakeContext([SUPPLIER, CONTRACT], {}, search_errors={SUPPLIER: denied, CONTRACT: denied, KB_DOCUMENT_NODE_TYPE: denied})
    with pytest.raises(AccessDenied):
        GraphService(context).get_graph()


def test_credential_errors_from_the_first_call_are_not_swallowed():
    class Broken(FakeContext):
        def get_agent_context(self):
            raise AwsCredentialsError("expired")

    with pytest.raises(AwsCredentialsError):
        GraphService(Broken([SUPPLIER], {})).get_graph()


def test_a_non_active_agent_context_is_noted():
    graph = GraphService(sample_context(status="UPDATING")).get_graph()
    assert any("status is UPDATING, not ACTIVE" in n for n in graph.notes)


def test_non_aws_errors_are_not_hidden():
    class Boom(FakeContext):
        def search_nodes_of_type(self, node_type, query):
            raise RuntimeError("programming error")

    with pytest.raises(RuntimeError):
        GraphService(Boom([SUPPLIER], {})).get_graph()


# =========================================================================== #
# Caching
# =========================================================================== #
def test_a_complete_graph_is_cached_and_refresh_bypasses_the_cache():
    context = sample_context()
    service = GraphService(context, cache=TTLCache(120))
    service.get_graph()
    searched_once = len(context.searched)
    service.get_graph()
    assert len(context.searched) == searched_once  # served from the cache
    service.get_graph(refresh=True)
    assert len(context.searched) == 2 * searched_once


def test_an_incomplete_graph_is_never_cached():
    context = sample_context(truncated_types=[SUPPLIER])
    service = GraphService(context, cache=TTLCache(120))
    service.get_graph()
    first = len(context.searched)
    service.get_graph()
    assert len(context.searched) == 2 * first


def test_callers_cannot_change_the_cached_graph():
    service = GraphService(sample_context(), cache=TTLCache(120))
    first = service.get_graph()
    first.nodes.clear()
    assert len(service.get_graph().nodes) == 5


# =========================================================================== #
# Wired to the real ContextService on stubbed clients
# =========================================================================== #
def test_the_full_flow_on_a_stubbed_context_client():
    from botocore.stub import ANY  # noqa: F401

    from tests.helpers import agent_context_response, ontology_response, search_item, search_response, stub, traverse_item, traverse_response

    settings = make_settings()
    clients = make_clients(settings)
    context_stub = stub(clients.context)
    context_stub.add_response("get_agent_context", agent_context_response())
    context_stub.add_response("get_ontology", ontology_response([SUPPLIER]))
    context_stub.add_response("search_agent_context", search_response([]))  # node type discovery, query 1
    context_stub.add_response("search_agent_context", search_response([]))  # node type discovery, query 2
    # two searches (the ontology type, then the document type), run in parallel, so their order is not fixed:
    # queue the same two kinds of response in either order by using ANY-style params (no params check).
    context_stub.add_response("search_agent_context", search_response([search_item("supplier:1", SUPPLIER, name="Alpha")]))
    context_stub.add_response("search_agent_context", search_response([]))
    context_stub.add_response("traverse_agent_context", traverse_response([traverse_item("document:1", KB_DOCUMENT_NODE_TYPE, [("supplier:1", "document:1", "T::RELATED_TO")], name="a.pdf")]))
    context_stub.add_response("traverse_agent_context", traverse_response([]))  # second round: the new neighbour document:1
    service = GraphService(ContextService(clients, settings), max_workers=1)  # one worker keeps the stub order deterministic
    graph = service.get_graph()
    assert {n.id for n in graph.nodes} == {"supplier:1", "document:1"}
    assert [(e.source, e.target) for e in graph.edges] == [("supplier:1", "document:1")]
    context_stub.assert_no_pending_responses()


def test_graph_endpoint_end_to_end_and_refresh_parameter():
    context = sample_context()
    service = GraphService(context)
    client = app_with({provide_graph_service: service})
    response = client.get("/api/graph")
    assert response.status_code == 200
    body = response.json()
    assert body["agent_context_id"] == "ac-test-context"
    assert body["node_type_counts"]["Invoice"] == 0
    assert len(body["nodes"]) == 5 and len(body["edges"]) == 4
    searched = len(context.searched)
    client.get("/api/graph")
    assert len(context.searched) == searched  # cached
    client.get("/api/graph?refresh=true")
    assert len(context.searched) == 2 * searched


def test_graph_endpoint_reports_aws_failures_with_the_error_envelope():
    class Broken(FakeContext):
        def get_agent_context(self):
            raise AccessDenied("Access denied for AWS operation 'GetAgentContext'.", details={"operation": "GetAgentContext", "missing_permission": "context:GetAgentContext"})

    client = app_with({provide_graph_service: GraphService(Broken([SUPPLIER], {}))})
    response = client.get("/api/graph")
    assert response.status_code == 403
    assert response.json()["error"]["details"]["missing_permission"] == "context:GetAgentContext"


# =========================================================================== #
# Service-defined nodes (ontology classes and properties...) and closure traversal
# =========================================================================== #
ONTOLOGY_CLASS = "AWS::CONTEXT::ONTOLOGY_CLASS"
ONTOLOGY_PROPERTY = "AWS::CONTEXT::ONTOLOGY_PROPERTY"
SCHEMA = "ontology-schema:http://example.test/oi-1#"


def context_with_ontology_nodes(**kwargs):
    nodes = {
        SUPPLIER: [("supplier:a", {"name": "Alpha"})],
        ONTOLOGY_CLASS: [(SCHEMA + "Supplier", {"classLabel": "Supplier"})],
        ONTOLOGY_PROPERTY: [(SCHEMA + "Supplier/name", {"classLabel": "name"})],
    }
    neighbours = {
        SCHEMA + "Supplier/name": TraverseOutcome(
            neighbors=[neighbour(SCHEMA + "Supplier", ONTOLOGY_CLASS, classLabel="Supplier")],
            edges=[edge(SCHEMA + "Supplier/name", SCHEMA + "Supplier", "rdfs:domain")],
        ),
    }
    return FakeContext([SUPPLIER], nodes, neighbours, discovered=[ONTOLOGY_CLASS, ONTOLOGY_PROPERTY, SUPPLIER], **kwargs)


def test_node_types_found_by_discovery_are_searched_once_and_returned():
    context = context_with_ontology_nodes()
    graph = GraphService(context).get_graph()
    searched = sorted(t for t, _ in context.searched)
    assert searched == sorted([SUPPLIER, KB_DOCUMENT_NODE_TYPE, ONTOLOGY_CLASS, ONTOLOGY_PROPERTY])  # SUPPLIER is not searched twice
    assert {n.id for n in graph.nodes} == {"supplier:a", SCHEMA + "Supplier", SCHEMA + "Supplier/name"}
    assert graph.node_type_counts["Ontology Property"] == 1 and graph.node_type_counts["Ontology Class"] == 1
    assert [(e.source, e.target, e.type) for e in graph.edges] == [(SCHEMA + "Supplier/name", SCHEMA + "Supplier", "rdfs:domain")]


def test_ontology_nodes_are_named_by_the_term_they_define_and_nothing_is_invented():
    graph = GraphService(context_with_ontology_nodes()).get_graph()
    names = {n.id: n.name for n in graph.nodes}
    assert names[SCHEMA + "Supplier"] == "Supplier"
    assert names[SCHEMA + "Supplier/name"] == "Supplier/name"  # the property is told apart from other 'name' properties
    bare = GraphService(FakeContext([SUPPLIER], {SUPPLIER: [("supplier:x", {})]})).get_graph()
    assert bare.nodes[0].name is None


def test_a_failed_discovery_is_noted_and_the_rest_of_the_graph_is_kept():
    context = context_with_ontology_nodes(discovery_error=AwsServiceUnavailable("timed out"))
    graph = GraphService(context).get_graph()
    assert graph.complete is False
    assert any("could not be discovered" in n for n in graph.notes)
    assert any(n.id == "supplier:a" for n in graph.nodes)


def test_traversal_follows_neighbours_of_neighbours_until_nothing_new_appears():
    chain = {
        "a:1": TraverseOutcome(neighbors=[neighbour("a:2", SUPPLIER)], edges=[edge("a:1", "a:2", "T::NEXT")]),
        "a:2": TraverseOutcome(neighbors=[neighbour("a:3", SUPPLIER)], edges=[edge("a:2", "a:3", "T::NEXT")]),
        "a:3": TraverseOutcome(neighbors=[neighbour("a:1", SUPPLIER)], edges=[edge("a:3", "a:1", "T::NEXT")]),
    }
    context = FakeContext([SUPPLIER], {SUPPLIER: [("a:1", {})]}, chain)
    graph = GraphService(context).get_graph()
    assert {n.id for n in graph.nodes} == {"a:1", "a:2", "a:3"}
    assert len(graph.edges) == 3
    assert sorted(context.traversed) == ["a:1", "a:2", "a:3"]  # a cycle does not loop
    assert graph.complete is True


def test_a_traversal_that_never_runs_out_of_new_nodes_is_reported_as_truncated():
    class Endless(FakeContext):
        def traverse(self, node_id):
            self.traversed.append(node_id)
            n = int(node_id.split(":")[1]) + 1
            return TraverseOutcome(neighbors=[neighbour(f"a:{n}", SUPPLIER)], edges=[edge(node_id, f"a:{n}", "T::NEXT")])

    graph = GraphService(Endless([SUPPLIER], {SUPPLIER: [("a:0", {})]})).get_graph()
    assert graph.truncated is True and graph.complete is False
    assert any("hit a result limit" in n for n in graph.notes)
