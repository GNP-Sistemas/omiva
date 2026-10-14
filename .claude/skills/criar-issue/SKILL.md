---
name: criar-issue
description: Abrir uma ou mais issues no GitHub do gnp_lms no padrão do projeto (Contexto com o estado real do código, Proposta, Critérios de aceite), perguntando antes quando faltar informação de produto. Use quando o usuário disser "crie uma issue", "abra uma issue" ou descrever um problema/funcionalidade para registrar depois.
argument-hint: "<descrição do que a issue deve tratar>"
---

# Criar issue

Siga a seção **"Fluxos recorrentes › Criar uma issue"** e o formato de
**"Issues"** do `AGENTS.md`.

Pedido: `$ARGUMENTS`

- Leia o código da área antes de escrever o Contexto: nomes de views, models,
  templates e URLs reais, não suposições.
- Se o usuário pediu perguntas antes ("monte perguntas antes de abrir"), faça
  e espere as respostas.
- Se o usuário disse para só apontar como está a estrutura hoje, a Proposta
  descreve o objetivo, não a implementação.
- Um assunto por issue. Issues relacionadas se citam nas duas pontas (edite a
  mais antiga para citar a nova).
- Não crie branch nem código: só a issue, a menos que o usuário peça.
- Responda com o link de cada issue criada.
