"""İskelet: paketler içe aktarılır ve sürüm taşır."""
import esm_agent
import esm_orchestrator


def test_surumler_ayni():
    assert esm_orchestrator.__version__ == esm_agent.__version__
