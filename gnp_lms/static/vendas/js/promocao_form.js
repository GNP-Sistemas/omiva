// Formset de itens da promoção (vendas/promocao_form.html): uma linha por
// produto e botão para adicionar linhas a partir do modelo vazio.
window.addEventListener('DOMContentLoaded', () => {
  const total = document.getElementById('id_itens-TOTAL_FORMS')
  const linhas = document.getElementById('promocao-itens')
  const modelo = document.getElementById('promocao-item-vazio')

  // Cada linha aceita um único produto: escolhido um select, os outros
  // dois da linha ficam desabilitados até ele voltar para vazio.
  const travarLinha = (linha) => {
    const selects = [...linha.querySelectorAll('select')]
    const escolhido = selects.find((select) => select.value)
    selects.forEach((select) => {
      select.disabled = Boolean(escolhido) && select !== escolhido
    })
  }

  linhas.querySelectorAll('tr').forEach(travarLinha)
  linhas.addEventListener('change', (event) => {
    if (event.target.matches('select')) {
      travarLinha(event.target.closest('tr'))
    }
  })

  document.getElementById('promocao-item-adicionar').addEventListener('click', () => {
    const indice = Number(total.value)
    linhas.insertAdjacentHTML('beforeend', modelo.innerHTML.replace(/__prefix__/g, indice))
    total.value = indice + 1
  })
})
