# Agricultural Knowledge Base (`/knowledge`)

Place official agricultural PDFs (e.g., **ICAR** crop management manuals, **ANGRAU** Vyavasaya Panchangam / package of practices in English or Telugu, state extension bulletins) inside this folder.

## How to Ingest PDFs into the Local Vector Store

From the project root (`kisan-alert-main`), run:

```bash
python ingest_knowledge.py
```

This extracts text page-by-page using PyMuPDF (`fitz`), embeds chunks with a multilingual sentence embedding model (`paraphrase-multilingual-MiniLM-L12-v2` via `sentence-transformers`, or Chroma's built-in ONNX embedder if `sentence-transformers` is not installed), and persists the local ChromaDB index in `./vector_store`.
