"""Streaming schema-validated JSON prefix arrays; metadata never adds routes."""


def iter_json_prefix_values(stream, name='input.json', key='prefixes'):
    """Read {prefixes: [string, ...]}, validating the complete JSON document.

    Inspect structural events, not dotted path strings: a metadata key literally
    named "prefixes.item" must never alias an element of the prefixes array.
    Consumers must exhaust this iterator before committing their output.
    """
    import ijson

    from .file_reader import MAX_LINE_COUNT

    found = False
    inside = False
    root_key = None
    depth = 0
    count = 0
    try:
        from ..core.operations.coverage import check_cancelled
        for index, (event, value) in enumerate(ijson.basic_parse(stream)):
            if index % 128 == 0:
                check_cancelled()
            if depth == 0:
                if event != 'start_map':
                    raise ValueError(f"JSON root in {name} must be an object")
                depth = 1
                continue
            if inside:
                if event == 'end_array':
                    inside = False
                    depth = 1
                    continue
                if event != 'string':
                    raise ValueError(f"JSON {key!r} items in {name} must be strings")
                count += 1
                if count > MAX_LINE_COUNT:
                    raise ValueError(f"JSON array exceeds the limit of {MAX_LINE_COUNT} items.")
                yield value
                continue
            if depth == 1 and event == 'map_key':
                root_key = value
                continue
            if depth == 1 and root_key is not None:
                if root_key == key:
                    if found:
                        raise ValueError(f"Duplicate JSON {key!r} array in {name}")
                    if event != 'start_array':
                        raise ValueError(f"JSON {key!r} in {name} must be an array")
                    found = inside = True
                    root_key = None
                    depth = 2
                    continue
                root_key = None
            if event in ('start_array', 'start_map'):
                depth += 1
            elif event in ('end_array', 'end_map'):
                depth -= 1
            if depth > 128:
                raise ValueError(f"JSON nesting in {name} exceeds the safety limit of 128")
        if not found:
            raise ValueError(f"Missing JSON {key!r} array in {name}")
    except ijson.JSONError as exc:
        raise ValueError(f"Invalid or truncated JSON in {name}; no complete result available.") from exc
