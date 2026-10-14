---
name: lancar-versao
description: Lançar uma versão do gnp_lms pelo git-flow do projeto. Escolhe o número (semver), audita o que acumulou na develop, cria release/X.Y.Z com bump e changelog, abre o PR para main e, depois do merge e do CI verde, cria a tag anotada, o GitHub Release e o back-merge. Também cobre hotfix. Use quando o usuário pedir para lançar, fechar ou subir uma versão, levar a develop para a main, ou fazer um hotfix.
argument-hint: "[versão ou nível: patch|minor|major|hotfix] [observações]"
---

# Lançar versão

Siga a seção **"Fluxos recorrentes › Lançar uma versão"** (ou **"Hotfix"**)
do `AGENTS.md`.

Argumentos: `$ARGUMENTS`

- Se as skills `release` e `pr-post-audit` estiverem disponíveis, use-as. A
  política do `AGENTS.md` (branches, arquivos do bump, formato do changelog)
  vale acima delas.
- Diga o número da versão e o motivo antes de criar a branch. Se o usuário
  pediu um número e o conteúdo indica outro, pergunte.
- Achado da auditoria que bloqueia o deploy é corrigido na própria
  `release/X.Y.Z` e explicado no PR. Achado que não bloqueia vira issue.
- O usuário faz o merge na `main`. Tag e Release só depois do CI verde no
  commit de merge; nunca com CI pendente ou vermelho.
- Termine com: versão e motivo, PRs incluídos, auditoria, CI, tag, link do
  Release, link do back-merge e o que o deploy exige.
