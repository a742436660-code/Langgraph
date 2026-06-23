from pathlib import Path

from sqlalchemy.orm import sessionmaker

from meteo_api.core.database import Base, create_db_engine
from meteo_api.models import records  # noqa: F401
from meteo_api.services.cases import CaseSearchService
from meteo_api.services.evaluations import EvaluationService
from meteo_api.services.files import FileIngestService
from meteo_api.services.memory import MemoryService
from meteo_api.services.reports import ReportContextService


def make_session(tmp_path: Path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    return db, engine


def test_ingest_micaps_persists_file_case_and_memory(tmp_path: Path):
    db, engine = make_session(tmp_path)
    data = Path("samples/sample_micaps_diamond4.txt").read_bytes()

    try:
        result = FileIngestService(db, upload_dir=tmp_path / "uploads").ingest_bytes(
            data=data,
            file_name="sample.micaps",
            session_id="session-a",
            user_id="user-a",
            question="请分析这个 MICAPS 文件",
            include_values=False,
        )

        assert result["session_id"] == "session-a"
        assert result["file_type"] == "micaps"
        assert result["summary"]["summary"]["mean"] == 3.5

        case_results = CaseSearchService(db).search(
            query="MICAPS diamond 4 格点",
            session_id="session-a",
        )
        assert case_results["results"]

        memory = MemoryService(db).list("session-a")
        assert memory["memories"][0]["memory_type"] == "last_file"
    finally:
        db.close()
        engine.dispose()


def test_evaluation_report_context_and_memory(tmp_path: Path):
    db, engine = make_session(tmp_path)

    try:
        evaluation = EvaluationService(db).evaluate_and_save(
            observed=[1, 2, 3],
            forecast=[1.5, 2.5, 2.0],
            metrics=["mae", "rmse", "corr", "ts"],
            threshold=2,
            missing_values=[9999],
            session_id="session-b",
            user_id="user-b",
            question="计算 MAE RMSE CORR TS",
        )

        assert evaluation["metrics"]["ts"] == 1.0
        assert evaluation["contingency"]["hits"] == 2

        context = ReportContextService(db).build_evaluation_context(
            session_id="session-b",
            evaluation_id=evaluation["evaluation_id"],
            question="生成评估报告",
        )
        assert context["llm_context"]["evaluation_result"]["metrics"]["mae"] == evaluation["metrics"]["mae"]

        memory = MemoryService(db).list("session-b")
        assert memory["memories"][0]["key"] == "last_threshold"
    finally:
        db.close()
        engine.dispose()
