from omiva.core.configuracoes import registrar_tarefa

# Tarefa criada em financeiro/migrations/0002_agendar_conferencia.py.
registrar_tarefa(
    "financeiro-conferir-saldos",
    "Conferir saldos com o gateway",
    "Compara o saldo de cada conta de recebimento no gateway com o livro-razão "
    "e avisa a equipe por e-mail quando há diferença.",
)
