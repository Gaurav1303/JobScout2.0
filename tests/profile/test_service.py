import json

from jobscout.llm import LLM, LLMSettings
from jobscout.profile import Profile, ingest_resume, load_profile, save_profile
from jobscout.store import make_engine
from tests.fakes import ScriptedChatModel

from .conftest import load_golden


def test_ingest_extracts_saves_and_keeps_a_copy(tmp_path):
    engine = make_engine(":memory:")
    path = load_golden("backend_engineer").write(tmp_path)
    result = ingest_resume(path, engine=engine, resumes_dir=tmp_path / "resumes", llm=None)
    assert result.extracted and result.method == "heuristic"
    stored = load_profile(engine)
    assert stored.profile.name == "Priya Raman"
    assert stored.resume_hash == result.stored.resume_hash
    assert (tmp_path / "resumes").joinpath(f"{stored.resume_hash[:12]}.pdf").exists()
    assert "Fincore Payments" in stored.resume_text


def test_same_resume_keeps_the_users_edits(tmp_path):
    engine = make_engine(":memory:")
    path = load_golden("icu_nurse").write(tmp_path)
    first = ingest_resume(path, engine=engine, resumes_dir=tmp_path / "r", llm=None)
    edited = first.stored.profile.model_copy(update={"target_roles": ["Travel ICU Nurse"]})
    save_profile(engine, edited)

    again = ingest_resume(path, engine=engine, resumes_dir=tmp_path / "r", llm=None)
    assert not again.extracted
    assert load_profile(engine).profile.target_roles == ["Travel ICU Nurse"]

    forced = ingest_resume(path, engine=engine, resumes_dir=tmp_path / "r", llm=None, force=True)
    assert forced.extracted
    assert load_profile(engine).profile.target_roles != ["Travel ICU Nurse"]


def test_new_resume_is_extracted_again_with_the_llm(tmp_path):
    engine = make_engine(":memory:")
    ingest_resume(load_golden("data_analyst").write(tmp_path), engine=engine, resumes_dir=tmp_path, llm=None)
    model = ScriptedChatModel(replies=[json.dumps({"name": "Chen Wei", "target_roles": ["Financial Analyst"]})])
    llm = LLM(LLMSettings(default={"provider": "ollama", "model": "m"}), model_factory=lambda ms: model)
    result = ingest_resume(load_golden("financial_analyst").write(tmp_path), engine=engine, resumes_dir=tmp_path, llm=llm)
    assert result.extracted and result.method == "llm"
    assert load_profile(engine).profile.target_roles == ["Financial Analyst"]


def test_save_profile_without_a_resume(tmp_path):
    engine = make_engine(":memory:")
    assert load_profile(engine) is None
    stored = save_profile(engine, Profile(target_roles=["Chef"]))
    assert stored.profile.target_roles == ["Chef"] and stored.resume_hash == ""
