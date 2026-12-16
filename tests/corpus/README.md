# Document corpus

`invalid/` holds documents a 1.0 consumer must refuse, one per file:

```json
{"error": "<text the refusal message contains>", "document": {"eq1_pulse": "1.0", ...}}
```

`tests/test_corpus.py` checks that `Document.model_validate` refuses each one with a message containing
`error`. Another consumer can run the same files against its own checks, so that the two agree on what is
refused; its messages need not match.
