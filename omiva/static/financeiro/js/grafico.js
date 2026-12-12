// Gráficos dos painéis (#11) e dos recebimentos (#32), com o Chart.js
// servido em financeiro/vendor/. Cada <canvas data-grafico="id"> lê os dados
// do json_script com aquele id (financeiro/_grafico.html, montados por
// views_paineis.dados_do_grafico):
// { rotulos: [...], empilhado, series: [{ rotulo, valores, tipo, eixo, moeda, cor }] }.
// Com `empilhado`, as barras de um dia se empilham (as negativas abaixo de
// zero). O script é carregado com defer, depois do Chart.js.
;(() => {
  if (typeof Chart === 'undefined') {
    return
  }
  const moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' })
  const inteiro = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 0 })
  const estilo = getComputedStyle(document.documentElement)
  const corMarca = estilo.getPropertyValue('--brand-color').trim() || '#4c1d95'
  const cores = {
    marca: corMarca,
    destaque: '#f59e0b',
    perigo: '#dc3545',
    'perigo-escuro': '#7f1d1d',
  }
  const corPadrao = [cores.marca, cores.destaque]
  const formatar = (serie, valor) => (serie && serie.moeda ? moeda : inteiro).format(valor)

  const desenhar = (canvas, dados) => {
    const serieDoEixo = (eixo) => dados.series.find((serie) => serie.eixo === eixo)
    const corDa = (serie, indice) => cores[serie.cor] || corPadrao[indice % corPadrao.length]

    new Chart(canvas, {
      data: {
        labels: dados.rotulos,
        datasets: dados.series.map((serie, indice) => ({
          type: serie.tipo,
          label: serie.rotulo,
          data: serie.valores,
          yAxisID: serie.eixo,
          backgroundColor: corDa(serie, indice),
          borderColor: corDa(serie, indice),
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
          x: { stacked: Boolean(dados.empilhado) },
          y: {
            stacked: Boolean(dados.empilhado),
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
  }

  document.querySelectorAll('canvas[data-grafico]').forEach((canvas) => {
    const fonte = document.getElementById(canvas.dataset.grafico)
    if (fonte) {
      desenhar(canvas, JSON.parse(fonte.textContent))
    }
  })
})()
