from omiva.core.configuracoes import registrar_tarefa

# Tarefas criadas em pagamentos/migrations/0002_agendar_tarefas.py, na ordem
# em que aparecem no painel.
registrar_tarefa(
    "pagamentos-reconciliar-pendentes",
    "Conferir pagamentos pendentes",
    "Consulta o gateway de pagamento sobre pagamentos pendentes cujo aviso não chegou e "
    "atualiza o status.",
)
registrar_tarefa(
    "pagamentos-cancelar-pedidos-vencidos",
    "Cancelar pedidos vencidos",
    "Cancela os pedidos cujo prazo de pagamento venceu sem pagamento e libera "
    "o cupom usado neles.",
)
registrar_tarefa(
    "pagamentos-reconciliar-estornos-disputas",
    "Conferir estornos e contestações",
    "Confere, pagamento a pagamento, estornos e contestações dos últimos 120 "
    "dias que o gateway não avisou. Consulta mais pesada, pensada para rodar "
    "uma vez por dia.",
)
