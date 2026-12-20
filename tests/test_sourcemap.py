import orjson

from erivo.domains.releases.sourcemap import SourceMap


def test_source_map_maps_position_and_context():
    sm = SourceMap(
        orjson.dumps(
            {
                "version": 3,
                "sources": ["a.ts"],
                "names": ["main"],
                "mappings": "AAAAA",
                "sourcesContent": ["throw Error()\nnext()"],
            }
        )
    )
    assert sm.lookup(1, 1) == {
        "filename": "a.ts",
        "lineno": 1,
        "colno": 1,
        "function": "main",
        "context_line": "throw Error()",
        "pre_context": [],
        "post_context": ["next()"],
    }
    assert sm.lookup(2, 1) is None


def test_source_map_preserves_unmapped_segments_and_negative_deltas():
    sm = SourceMap(
        orjson.dumps(
            {
                "version": 3,
                "sources": ["a.ts", "b.ts"],
                "sourceRoot": "src",
                "names": [],
                "mappings": "ACAA,CDAA,C",
            }
        )
    )
    assert sm.lookup(1, 1)["filename"] == "src/b.ts"
    assert sm.lookup(1, 2)["filename"] == "src/a.ts"
    assert sm.lookup(1, 3) is None
