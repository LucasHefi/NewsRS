"""Pinned public model metadata; file hashes establish byte identity, not origin."""
from dataclasses import dataclass

PUBLISHER = "Serveurperso"
REPOSITORY = "Serveurperso/YuE2-GGUF"
REVISION = "e630f2b8f6aedf8254c3186438633c1b5eeaf80a"
MODEL_URL = f"https://huggingface.co/{REPOSITORY}/tree/{REVISION}"
LICENSE_URL = f"https://huggingface.co/{REPOSITORY}/blob/{REVISION}/LICENSE"
UPSTREAM_URL = "https://huggingface.co/m-a-p/YuE2-3B"
ENGINE_URL = "https://github.com/ServeurpersoCom/yue2.cpp"
ENGINE_REVISION = "ecf74c145505acc5a726331a3e70a802656b7c31"


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    sha256: str
    variant: str


FILES = (
    ModelFile("YuE2-3B-Q8_0.gguf", 3810232064, "41121ce97786d7795a325bcf123ca196956c03bb252c9e75384cfc1f2fc19e6b", "Q8_0"),
    ModelFile("YuE2-Vae-F32.gguf", 530497344, "93e49dfb1970e89ad64cacb17cf13b5d05f6bb30ef7ed3adae3050bcb728638a", "F32"),
)
ALTERNATIVES = (
    ModelFile("YuE2-3B-Q5_K_M.gguf", 2622936832, "cd3efd250b734a229172800f08f33a893ad1f66b521666e176cdae4a0729b281", "Q5_K_M"),
    ModelFile("YuE2-3B-Q6_K.gguf", 2943331072, "42068d5e57713df11b9f6a5a3751072d9bbefe231d1d088f9c100e026ffa4ef9", "Q6_K"),
)

MODEL_IDS = {
    'yue2-3b-q8_0': FILES[0],
    'yue2-3b-q5_k_m': ALTERNATIVES[0],
    'yue2-3b-q6_k': ALTERNATIVES[1],
}


def files_for_model(model_id: str) -> tuple[ModelFile, ModelFile]:
    return MODEL_IDS[model_id], FILES[1]


def license_acknowledged(session) -> bool:
    from sqlalchemy import select
    from newsrs.models import ModelLicenseAcknowledgment
    return bool(session.scalar(select(ModelLicenseAcknowledgment.id).where(
        ModelLicenseAcknowledgment.repository == REPOSITORY, ModelLicenseAcknowledgment.revision == REVISION,
        ModelLicenseAcknowledgment.license_id == 'cc-by-nc-4.0').limit(1)))
