from pathlib import Path

import pytest
import yaml

from app.ai.params import DEFAULT_PARAMS_FILE, ParamsError, load_params

TEST_PARAMS_FILE = Path(__file__).parents[1] / "params.test.yaml"


def _write(tmp_path: Path, change) -> Path:
    """A copy of the test parameters with one change applied."""
    data = yaml.safe_load(TEST_PARAMS_FILE.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "params.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_the_real_params_file_is_valid() -> None:
    real = load_params(DEFAULT_PARAMS_FILE)

    assert real.llm.provider_order[0] == "sarvam"  # Sarvam is the first-choice provider
    assert real.llm.providers["gemini"].structured_method is None  # "default" lets LangChain choose
    assert real.embeddings.dimensions == 768  # the dimension of the Pinecone index


def test_a_misspelt_name_is_reported_instead_of_ignored(tmp_path: Path) -> None:
    path = _write(tmp_path, lambda data: data["llm"].update(temprature=0.9))

    with pytest.raises(ParamsError, match=r"llm\.temprature: Extra inputs are not permitted"):
        load_params(path)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda d: d["llm"].update(temperature=5), "llm.temperature"),
        (lambda d: d["llm"].update(provider_order=["sarvam", "sarvam"]), "lists a provider twice"),
        (lambda d: d["llm"]["providers"].pop("groq"), "have no entry under providers"),
        (lambda d: d["llm"].update(request_budget_seconds=10), "at least call_timeout_seconds"),
        (lambda d: d["llm"]["providers"]["groq"].update(reasoning=True), "only openrouter"),
        (lambda d: d["knowledge_base"].update(chunk_overlap_chars=300), "at most half of chunk_size_chars"),
        (lambda d: d["retrieval"].update(strategy="rerank"), "'dense', 'sparse' or 'hybrid'"),
        (lambda d: d["retrieval"]["hybrid"].update(fusion="max"), "'rrf' or 'weighted'"),
        (lambda d: d["retrieval"]["hybrid"].update(candidates=2), "candidates must be at least top_k"),
        (lambda d: d["plans"]["prompt_versions"].update(diet="v9"), "diet_v9.md does not exist"),
        (lambda d: d.pop("retrieval"), "retrieval: Field required"),
    ],
)
def test_values_that_cannot_work_stop_the_app_with_a_clear_message(
    tmp_path: Path, change, problem: str
) -> None:
    with pytest.raises(ParamsError) as error:
        load_params(_write(tmp_path, change))
    assert problem in str(error.value)


def test_a_missing_file_says_which_file(tmp_path: Path) -> None:
    with pytest.raises(ParamsError, match="could not be read"):
        load_params(tmp_path / "nowhere.yaml")
