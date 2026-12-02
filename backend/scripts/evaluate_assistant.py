"""Compare read-only retrieval: python -m scripts.evaluate_assistant corpus.json.

Corpus: {"cases": [{"id": "decision", "workspace_id": "UUID", "question": "...",
"relevant_node_keys": ["Issue:1", "DocumentSection:upload/a/1"]}]}.
--ollama explicitly enables local inference; no Jev calls or graph writes.
"""
import argparse
import asyncio
import json
from pathlib import Path



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--env-file', type=Path, help='Load local service configuration before connecting')
    parser.add_argument('--ollama', action='store_true', help='Run local model inference for both modes')
    args = parser.parse_args()
    if args.env_file:
        from dotenv import load_dotenv
        load_dotenv(args.env_file)
    from app.config import settings
    from app.db.neo4j_driver import get_driver, close_driver
    from app.services.assistant_evaluation import EvaluationCorpus, evaluate, inspect_workspace_readiness
    from app.services.assistant_evidence import Neo4jEvidenceRetriever
    from app.services.ollama_assistant import OllamaAssistantProvider
    corpus = EvaluationCorpus.model_validate_json(args.corpus.read_text())

    def answerer(case, evidence):
        class FixedRetriever:
            def retrieve(self, workspace_id, question):
                return evidence
        provider = OllamaAssistantProvider(FixedRetriever(), base_url=settings.ollama_base_url,
                                          model=settings.ollama_model, timeout_seconds=90)
        return asyncio.run(provider.answer(workspace_id=case.workspace_id, question=case.question, history=()))

    try:
        readiness = inspect_workspace_readiness(get_driver(), [case.workspace_id for case in corpus.cases])
        result = evaluate(corpus, lambda expand: Neo4jEvidenceRetriever(get_driver, expand_graph=expand),
                          answerer=answerer if args.ollama else None)
        result["graph_readiness"] = readiness
    finally:
        close_driver()
    output = json.dumps(result, indent=2, sort_keys=True) + '\n'
    if args.output:
        args.output.write_text(output)
    else:
        print(output, end='')


if __name__ == '__main__':
    main()
