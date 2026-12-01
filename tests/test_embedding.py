from jobhunt.embedding import Embedder


def test_embedding_is_deterministic():
    e = Embedder(512)
    a, b = e.embed("machine learning engineer python"), e.embed("machine learning engineer python")
    assert a == b


def test_embedding_is_unit_norm():
    e = Embedder(512)
    v = e.embed("kubernetes terraform aws sre")
    norm = sum(x * x for x in v)
    assert abs(norm - 1.0) < 1e-6


def test_embedding_similar_terms_are_closer():
    e = Embedder(512)
    a = e.embed("machine learning engineer python pytorch")
    b = e.embed("machine learning engineer python pytorch llm")
    c = e.embed("real estate agent sales leasing")
    assert e.cosine(a, b) > e.cosine(a, c)


def test_embed_db_literal_shape():
    e = Embedder(4)
    lit = e.embed_db("hello")
    assert lit.startswith("[") and lit.endswith("]")
    assert len(lit.split(",")) == 4
