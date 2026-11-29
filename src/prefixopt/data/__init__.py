"""Streaming text/CSV/JSON import, strict exclusions and atomic output.

file_reader and text_tokens share the dirty-text grammar with GUI hints.
json_reader validates structured prefix arrays; source_paths resolves API
file arguments. GUI pasted text uses the same readers as disk/STDIN input.
"""
