// Gráfico dos painéis (#11), com o Chart.js servido em
// financeiro/vendor/. Os dados vêm do servidor por json_script
// (financeiro/_grafico.html, montados por views_paineis.dados_do_grafico):
// { rotulos: [...], series: [{ rotulo, valores, tipo, eixo, moeda }] }.
// O script é carregado com defer, depois do Chart.js.
;(() => {
  const canvas = document.getElementById('grafico-painel')
  const fonte = document.getElementById('grafico-dados')
  if (!canvas || !fonte || typeof Chart === 'undefined') {
    return
  }
  const dados = JSON.parse(fonte.textContent)
  const moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' })
  const inteiro = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 0 })
  const estilo = getComputedStyle(document.documentElement)
  const corMarca = estilo.getPropertyValue('--brand-color').trim() || '#4c1d95'
  const cores = [corMarca, '#f59e0b']
  const formatar = (serie, valor) => (serie && serie.moeda ? moeda : inteiro).format(valor)
  const serieDoEixo = (eixo) => dados.series.find((serie) => serie.eixo === eixo)

  new Chart(canvas, {
    data: {
      labels: dados.rotulos,
      datasets: dados.series.map((serie, indice) => ({
        type: serie.tipo,
        label: serie.rotulo,
        data: serie.valores,
        yAxisID: serie.eixo,
        backgroundColor: cores[indice % cores.length],
        borderColor: cores[indice % cores.length],
        tension: 0,
        pointRadius: 2,
        order: serie.tipo === 'line' ? 0 : 1,
      })),
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        y: {
          beginAtZero: true,
          position: 'left',
          ticks: {
            // Contagem (cliques, vendas) só tem passos inteiros.
            precision: serieDoEixo('y')?.moeda ? undefined : 0,
            callback: (valor) => formatar(serieDoEixo('y'), valor),
          },
        },
        y1: {
          // Só aparece quando uma série usa o eixo da direita.
          display: 'auto',
          beginAtZero: true,
          position: 'right',
          grid: { drawOnChartArea: false },
          ticks: { precision: 0 },
        },
      },
      plugins: {
        tooltip: {
          callbacks: {
            label: (contexto) =>
              `${contexto.dataset.label}: ${formatar(
                dados.series[contexto.datasetIndex],
                contexto.parsed.y,
              )}`,
          },
        },
      },
    },
  })
})()
