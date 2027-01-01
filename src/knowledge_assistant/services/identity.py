"""Document narrator resolution. Never infer a speaker from unrelated memories."""
import re

FIRST_PERSON = re.compile(r"\b(?:I|my|me|mine|myself)\b", re.I)
INTRO = re.compile(r"(?im)^\s*my name is ([^.,;!?\n]{1,100})(?=[.,;!?\n]|$)")
SELF_IDENTIFICATION = re.compile(
    r"(?i)\b(?:i\s+am|i['’]m|this\s+is)\s+([A-Za-z][A-Za-z'’-]*(?:\s+[A-Za-z][A-Za-z'’-]*){0,3}?)(?=\s+(?:and|but|i|my|we|the)\b|[.,;!?\n]|$)"
)


def narrator_for(chunks, supplied=None):
    names = {}
    for chunk in chunks:
        for name in INTRO.findall(chunk["text"]):
            name = " ".join(name.split())
            if valid_name(name) and not re.search(r"\b(and|but|from|who)\b", name, re.I):
                names[name.casefold()] = name
        for name in SELF_IDENTIFICATION.findall(chunk["text"]):
            name = " ".join(name.split())
            if valid_name(name) and all(part[0].isupper() for part in name.split()) and name.casefold() not in {"going", "working", "trying", "doing", "feeling", "happy", "sad", "in", "at"}:
                names[name.casefold()] = name
    if supplied:
        supplied = " ".join(supplied.split())
        if not valid_name(supplied):
            raise ValueError("Enter a narrator name using letters, spaces, apostrophes or hyphens.")
        if names and set(names) != {supplied.casefold()}:
            raise ValueError("Narrator conflicts with a self-introduction in the document.")
        return supplied
    return next(iter(names.values())) if len(names) == 1 else None


def valid_name(name):
    return (1 <= len(name) <= 100 and name[0].isalpha() and len(name.split()) <= 6
            and all(c.isalpha() or c in " '-’" for c in name)
            and not FIRST_PERSON.fullmatch(name))



def resolve_facts(extraction, chunks, narrator):
    """Resolve first-person endpoints only when the cited text supports the speaker."""
    texts = {c["chunk_id"]: c["text"] for c in chunks}

    def speaker(value):
        return value.strip().casefold() == "@narrator" or FIRST_PERSON.fullmatch(value.strip())

    entities = [e for e in extraction.entities if not speaker(e.canonical_name)]
    relations = []
    for relation in extraction.relations:
        changes = {key: narrator for key in ("source", "target") if speaker(getattr(relation, key))}
        if changes:
            text = texts.get(relation.evidence_chunk_id, "")
            if not narrator or relation.quote not in text or not FIRST_PERSON.search(relation.quote):
                continue
            relation = relation.model_copy(update=changes)
        relations.append(relation)
    return extraction.model_copy(update={"entities": entities, "relations": relations})
