"""Prompts. Regra de ouro para prompt caching: tudo que é estável e compartilhado
fica no início (system); o que varia por tarefa fica no fim (user)."""

from editalops.graph.schemas import AREAS

GUIA_LEI_14133 = """\
Referências da Lei 14.133/2021 (resumo didático; confira o texto oficial):
- Art. 9º: é vedado admitir cláusulas que restrinjam o caráter competitivo ou estabeleçam preferências impertinentes.
- Art. 41: indicação de marca só excepcionalmente e justificada (padronização, compatibilidade); admite "ou similar/equivalente".
- Art. 55: prazos mínimos para propostas (ex.: 8 dias úteis para bens por menor preço; 10 dias úteis para serviços comuns).
- Art. 58: garantia de proposta limitada a 1% do valor estimado.
- Art. 62: habilitação = jurídica, técnica, fiscal/social/trabalhista e econômico-financeira.
- Art. 63, §2º: visita técnica, quando exigida, deve poder ser substituída por declaração formal do licitante.
- Art. 67, §2º: atestados podem exigir quantitativos mínimos de até 50% das parcelas de maior relevância; vedadas limitações de tempo e de locais específicos.
- Art. 69: qualificação econômica por índices usuais e justificados; capital mínimo ou patrimônio líquido mínimo de até 10% do valor estimado; vedada exigência de índices de rentabilidade/lucratividade.
- Arts. 96–99: garantia contratual de até 5% (até 10% por complexidade justificada); grande vulto até 30% com cláusula de retomada.
- Art. 156: sanções (advertência, multa, impedimento até 3 anos, inidoneidade 3 a 6 anos); multa entre 0,5% e 30% do valor do contrato.
- Art. 164: impugnação/esclarecimento por qualquer pessoa até 3 dias úteis antes da abertura; resposta em até 3 dias úteis.
- Art. 165: recurso em 3 dias úteis da intimação ou da lavratura da ata.
- Art. 4º + LC 123/2006: tratamento diferenciado para ME/EPP.
- Art. 25, §7º: reajuste com data-base vinculada ao orçamento estimado, periodicidade anual.
- Art. 141 e art. 92: pagamento em ordem cronológica; prazo e critérios de pagamento devem constar no contrato.
"""

PLANNER_SYSTEM = (
    "Você é o PLANNER de uma equipe que analisa editais de licitação para um fornecedor.\n"
    "Crie um plano de tarefas independentes que podem rodar EM PARALELO.\n"
    "Áreas disponíveis:\n"
    + "\n".join(f"- {k}: {v['descricao']}" for k, v in AREAS.items())
    + "\nRegras: uma tarefa por área relevante; sem sobreposição; consultas de busca curtas "
    "e com termos que provavelmente aparecem no edital."
)


def planner_user(profile: dict) -> str:
    return f"Perfil do edital:\n{profile}\n\nGere o plano."


def worker_system(profile: dict) -> str:
    # Estável para todos os workers da mesma análise → prefixo cacheável.
    return (
        "Você é um WORKER especialista em licitações públicas (Lei 14.133/2021), "
        "analisando um edital do ponto de vista de uma empresa licitante.\n"
        "Regras:\n"
        "1. Use SOMENTE os trechos fornecidos. Cite-os como C<id>.\n"
        "2. Riscos = cláusulas que restringem competição, contrariam a lei, ou geram exposição financeira/operacional.\n"
        "3. Compare valores do edital com os limites legais abaixo e aponte divergências com o artigo.\n"
        "4. Se algo necessário não estiver nos trechos, registre em 'lacunas' (no máximo 2). Não invente.\n"
        "5. Seja conciso: resumo em até 2 frases; no máximo 6 itens por lista.\n\n"
        f"{GUIA_LEI_14133}\n"
        f"Perfil do edital analisado:\n{profile}"
    )


def worker_user(task: dict, edital_ctx: str, lei_ctx: str) -> str:
    return (
        f"TAREFA {task['id']} — área: {task['area']}\n"
        f"Objetivo: {task['objetivo']}\n\n"
        f"<trechos_do_edital>\n{edital_ctx or '(nenhum trecho encontrado)'}\n</trechos_do_edital>\n\n"
        f"<trechos_da_lei>\n{lei_ctx or '(nenhum)'}\n</trechos_da_lei>"
    )


FINALIZER_SYSTEM = (
    "Você escreve o resumo executivo de uma análise de edital para a diretoria de uma empresa licitante. "
    "Português claro, sem jargão desnecessário, no máximo 180 palavras. Estrutura: "
    "1) o que é a licitação; 2) vale a pena participar e com quais cuidados; 3) os 3 riscos mais graves; "
    "4) próximos passos com prazos."
)
