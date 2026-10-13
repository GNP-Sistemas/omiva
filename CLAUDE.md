# gnp_lms: convenções do projeto

Projeto Django 6.1 (cookiecutter-django), templates Django + Bootstrap 5.

## Front-end: JS e CSS sempre em arquivos separados

O site roda com Content Security Policy sem `'unsafe-inline'` (issue #157).
Código inline nos templates é bloqueado em silêncio pelo navegador. Por isso:

- **JS** vai em `gnp_lms/static/<app>/js/<pagina>.js` e é carregado no
  `{% block javascript %}` com `{{ block.super }}` e
  `<script defer src="{% static '...' %}"></script>`.
- **CSS** vai em `gnp_lms/static/<app>/css/<pagina>.css`, carregado no
  `{% block css %}`.
- **Dados do servidor para o JS**: `{{ valor|json_script:"id" }}` ou atributos
  `data-*`. Nunca interpolar valores dentro de JS.
- **Eventos**: `addEventListener` no `.js`, nunca `onclick=`/`onsubmit=` etc.
- **Estilo**: classes no `.css`, nunca `style="..."` nem `<style>`.
- Comportamentos genéricos ligados por `data-*` (ex.: `data-confirmar-remocao`,
  `data-desabilitar-ao-enviar`) ficam em `gnp_lms/static/base/js/base.js`.
- Biblioteca de terceiros servida localmente vai em
  `gnp_lms/static/<app>/vendor/<lib>-<versao>/`, sem editar os arquivos do
  pacote. Se o JS termina com `//# sourceMappingURL=...`, copie também o
  `.map`: o `collectstatic` de produção falha sem ele
  (`gnp_lms/core/tests/test_collectstatic.py`).

Exceções:

- Templates de e-mail (`templates/**/email/`): cliente de e-mail exige estilo
  inline e a CSP não se aplica a eles.
- `<script type="application/json">` (é o que o `json_script` gera): não executa.
- O `<style {% csp_nonce_attr %}>` de `base/base.html`, que injeta a cor do
  painel. Valor dinâmico de CSS que não cabe num arquivo estático usa o nonce da
  CSP; isso é exceção, não padrão.

`gnp_lms/core/tests/test_templates_sem_inline.py` falha se alguma regra for
quebrada. A política fica em `CSP_POLITICA` (`config/settings/base.py`) e o
modo em `DJANGO_CSP_MODO` (`report-only`, `enforce`, `off`). Origem externa
nova precisa entrar na política. Detalhes em `docs/frontend.rst`.

## Fluxo de trabalho

- Git-flow, com versionamento semântico (`vMAJOR.MINOR.PATCH`). `main` é o
  que está em produção e cada merge nela recebe uma tag; `develop` é a
  integração da próxima versão. Nenhum commit direto em `main` ou `develop`:
  tudo entra por PR.
  - **feature/fix**: `feature/<issue>-<descricao>` ou `fix/<issue>-<descricao>`
    saem de `develop` e voltam para `develop`.
  - **release**: `release/X.Y.Z` sai de `develop` quando a versão está
    fechada. Nela só entram o bump de `version` no `pyproject.toml` (e no
    `uv.lock`), a seção da versão no `CHANGELOG.md` e correções da
    estabilização. PR `release/X.Y.Z` → `main`; depois do merge, com o CI
    verde no commit de merge, tag anotada `vX.Y.Z` nesse commit, GitHub
    Release com as notas do changelog e PR `main` → `develop` para trazer o
    bump de volta.
  - **hotfix**: `hotfix/X.Y.Z` sai de `main` (bug urgente em produção), sobe
    o PATCH, PR → `main`, tag, e PR `main` → `develop`.
  - Tags são anotadas e nunca reescritas. Uma versão com problema é corrigida
    por outra versão.
- `pre-commit` (ruff, ruff-format, djLint) é gate de CI: rode
  `pre-commit run --files <arquivos>` antes de commitar.
- djLint reformata o template inteiro de forma errada se um comentário
  `{# ... #}` contiver uma tag HTML literal: não cite tags em comentários.
- Testes: `just pytest` (roda no container `django` do compose local).
