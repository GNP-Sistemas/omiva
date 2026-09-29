from gnp_lms.core.configuracoes import registrar_tarefa

# Tarefas criadas em pagamentos/migrations/0006_agendar_reconciliacoes.py e
# 0007_agendar_cancelamento_pedidos.py, na ordem em que aparecem no painel.
registrar_tarefa(
    "pagamentos-reconciliar-pendentes",
    "Conferir pagamentos pendentes",
    "Consulta a Stripe sobre pagamentos pendentes cujo aviso não chegou e "
    "atualiza o status.",
)
registrar_tarefa(
    "pagamentos-cancelar-pedidos-vencidos",
    "Cancelar pedidos vencidos",
    "Cancela os pedidos cujo prazo de pagamento venceu sem pagamento e libera "
    "o cupom usado neles.",
)
registrar_tarefa(
    "pagamentos-reconciliar-eventos-nao-entregues",
    "Reprocessar avisos não entregues da Stripe",
    "Busca em lote os avisos de estorno e contestação que a Stripe não "
    "conseguiu entregar nos últimos dias e os processa. Consulta leve, "
    "pensada para rodar algumas vezes ao dia.",
)
registrar_tarefa(
    "pagamentos-reconciliar-estornos-disputas",
    "Conferir estornos e contestações",
    "Confere, pagamento a pagamento, estornos e contestações dos últimos 120 "
    "dias que a Stripe não avisou. Consulta mais pesada, pensada para rodar "
    "uma vez por dia.",
)
