from textwrap import dedent

import pytest

from migrate_ai.adapters.pydantic_v2 import MAX_SOURCE_BYTES, propose


def test_direct_model_call_preserves_utf8_crlf_and_surrounding_code():
    source = (
        dedent("""\
        from pydantic import BaseModel as PydanticModel

        class Item(PydanticModel):
            name: str

        values = ("café", Item(name="café").dict())  # Leave intact.
        unrelated = Other().dict()
        with_options = Item(name="a").dict(exclude_none=True)
        """)
        .replace("\n", "\r\n")
        .encode()
    )

    candidate, edits = propose(source)

    assert candidate == source.replace(b".dict())", b".model_dump())", 1)
    assert [(edit.line, edit.model) for edit in edits] == [(6, "Item")]


@pytest.mark.parametrize(
    "source",
    [
        "from pydantic.v1 import BaseModel\nclass Item(BaseModel):\n    name: str\nItem(name='a').dict()",
        "from pydantic import BaseModel\nclass Item(BaseModel):\n    name: str | None\nItem(name='a').dict()",
        "from pydantic import BaseModel\nclass Item(BaseModel):\n    name: str\ndef f(Item):\n    return Item(name='a').dict()",
        "from pydantic import BaseModel\nclass Item(BaseModel):\n    name: str\n    def dict(self):\n        return {}\nItem(name='a').dict()",
        "from pydantic import BaseModel\nclass Item(BaseModel):\n    name: str\nItem.dict = custom\nItem(name='a').dict()",
    ],
)
def test_ambiguous_calls_are_left_unchanged(source):
    original = source.encode()
    assert propose(original) == (original, [])


def test_source_size_is_bounded():
    with pytest.raises(ValueError, match="exceeds"):
        propose(b" " * (MAX_SOURCE_BYTES + 1))
