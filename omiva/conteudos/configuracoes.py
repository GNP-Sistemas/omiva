from omiva.core.configuracoes import registrar_tarefa

# Tarefa criada em conteudos/migrations/0003_agendar_limpeza_de_envios.py.
registrar_tarefa(
    "conteudos-limpar-envios-abandonados",
    "Apagar envios abandonados",
    "Apaga os uploads de vídeo e arquivo da área do produtor que pararam no meio "
    "há mais de 24 horas, liberando o disco.",
)
