---
name: resolver-issue
description: Resolver uma issue do Omiva de ponta a ponta. Cria a branch no padrão a partir da develop, audita a issue contra o código, faz perguntas antes de codar, monta o plano, implementa com testes e changelog e abre o PR para develop. Use quando o usuário disser "resolver a issue N", "vamos para a issue N" ou "audite a issue N".
argument-hint: "<número da issue> [observações]"
---

# Resolver issue

Siga a seção **"Fluxos recorrentes › Resolver uma issue"** do `AGENTS.md`, com
todas as regras do arquivo (CSP, git-flow, padrão de commit/PR, testes).

Argumentos: `$ARGUMENTS` (o primeiro é o número da issue).

Pontos que costumam ser esquecidos:

- O usuário pode já ter criado a branch e feito o checkout. Confira antes de
  criar outra.
- Auditar significa conferir no código se a issue ainda vale. Se ela já
  estiver resolvida ou desatualizada, diga isso antes das perguntas.
- Pare depois das perguntas e espere as respostas. Se o pedido foi "monte o
  plano", pare também depois do plano.
- A auditoria é **sempre** feita com a skill `iss-audit`, e as perguntas
  vêm **sempre** antes de codar, mesmo que o pedido não peça (padrão do
  repositório, ver `AGENTS.md`). Se `verification-planning` estiver
  disponível e a mudança for grande, use-a para o plano de testes.
- Commit, push e PR só quando o usuário mandar.
