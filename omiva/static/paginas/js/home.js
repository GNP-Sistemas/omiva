// Vitrines da home (issue #247). Cada [data-vitrine] tem uma faixa de cards
// com rolagem horizontal ([data-vitrine-faixa], scroll-snap no CSS) que já
// funciona sem JS (dedo, trackpad, teclado). Este script só liga as setas
// ([data-vitrine-anterior]/[data-vitrine-proximo], ocultas no HTML):
// aparecem quando a faixa transborda, rolam uma tela de cards por clique e
// ficam desabilitadas no início e no fim. A animação segue o
// scroll-behavior do CSS, que respeita prefers-reduced-motion.

// Folga para arredondamento de subpixel no scrollLeft.
const FOLGA_PX = 1

document.querySelectorAll('[data-vitrine]').forEach((vitrine) => {
  const faixa = vitrine.querySelector('[data-vitrine-faixa]')
  const anterior = vitrine.querySelector('[data-vitrine-anterior]')
  const proximo = vitrine.querySelector('[data-vitrine-proximo]')

  const atualizar = () => {
    const transborda = faixa.scrollWidth - faixa.clientWidth > FOLGA_PX
    vitrine.classList.toggle('vitrine-com-setas', transborda)
    anterior.hidden = !transborda
    proximo.hidden = !transborda
    anterior.disabled = faixa.scrollLeft <= FOLGA_PX
    proximo.disabled =
      faixa.scrollLeft + faixa.clientWidth >= faixa.scrollWidth - FOLGA_PX
  }

  anterior.addEventListener('click', () => {
    faixa.scrollBy({ left: -faixa.clientWidth })
  })
  proximo.addEventListener('click', () => {
    faixa.scrollBy({ left: faixa.clientWidth })
  })
  faixa.addEventListener('scroll', atualizar, { passive: true })
  new ResizeObserver(atualizar).observe(faixa)
  atualizar()
})
