// Formset de itens com um produto por linha (criar pedido pelo admin e
// cadastro de promoção). O container [data-itens-formset] traz o prefixo do
// formset em data-prefixo; dentro dele:
// - [data-itens-linhas]: as linhas; [data-itens-modelo]: template da linha
//   vazia (__prefix__); [data-itens-adicionar]: botão de nova linha;
// - [data-itens-remover]: tira a linha da tela e renumera as demais (só no
//   formset que não edita itens salvos; o da promoção usa o DELETE);
// - [data-itens-preco] e [data-itens-total]: prévia do preço de cada linha e
//   do total, a partir do data-preco da opção escolhida. É só exibição: o
//   valor cobrado é calculado no servidor.
window.addEventListener('DOMContentLoaded', () => {
  const moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' })

  document.querySelectorAll('[data-itens-formset]').forEach((container) => {
    const prefixo = container.dataset.prefixo
    const totalForms = container.querySelector(`#id_${prefixo}-TOTAL_FORMS`)
    const linhas = container.querySelector('[data-itens-linhas]')
    const modelo = container.querySelector('[data-itens-modelo]')
    const total = container.querySelector('[data-itens-total]')
    const indiceAtual = new RegExp(`^(id_)?${prefixo}-\\d+-`)

    const precoDaLinha = (linha) => {
      const opcao = linha.querySelector('select').selectedOptions[0]
      return opcao && opcao.dataset.preco ? Number(opcao.dataset.preco) : null
    }

    const atualizarPrecos = () => {
      let soma = 0
      linhas.querySelectorAll('[data-itens-linha]').forEach((linha) => {
        const preco = precoDaLinha(linha)
        const celula = linha.querySelector('[data-itens-preco]')
        if (celula) {
          celula.textContent = preco === null ? '-' : moeda.format(preco)
        }
        soma += preco || 0
      })
      if (total) {
        total.textContent = moeda.format(soma)
      }
    }

    // Depois de remover uma linha, os índices voltam a ser 0..n-1: o
    // formset lê exatamente TOTAL_FORMS linhas, em sequência.
    const renumerar = () => {
      const restantes = linhas.querySelectorAll('[data-itens-linha]')
      restantes.forEach((linha, indice) => {
        linha.querySelectorAll('[name], [id], [for]').forEach((campo) => {
          for (const atributo of ['name', 'id', 'for']) {
            const valor = campo.getAttribute(atributo)
            if (valor && indiceAtual.test(valor)) {
              campo.setAttribute(atributo, valor.replace(indiceAtual, `$1${prefixo}-${indice}-`))
            }
          }
        })
      })
      totalForms.value = restantes.length
    }

    container.querySelector('[data-itens-adicionar]').addEventListener('click', () => {
      const indice = Number(totalForms.value)
      linhas.insertAdjacentHTML('beforeend', modelo.innerHTML.replace(/__prefix__/g, indice))
      totalForms.value = indice + 1
      atualizarPrecos()
    })

    linhas.addEventListener('change', (event) => {
      if (event.target.matches('select')) {
        atualizarPrecos()
      }
    })

    linhas.addEventListener('click', (event) => {
      const botao = event.target.closest('[data-itens-remover]')
      if (botao) {
        botao.closest('[data-itens-linha]').remove()
        renumerar()
        atualizarPrecos()
      }
    })

    atualizarPrecos()
  })
})
