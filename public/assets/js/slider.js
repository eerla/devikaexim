// slider
const slider = document.querySelector('.product-slider');
if (slider) {
  const track = slider.querySelector('.slider-container');
  const slides = Array.from(track.querySelectorAll('.slide'));
  let active = 0;
  let timer;
  function advance(step) {
    active = (active + step + slides.length) % slides.length;
    track.style.transform = 'translateX(' + (-100 * active) + '%)';
    slides.forEach((slide, i) => slide.setAttribute('aria-hidden', String(i !== active)));
  }
  function resume() {
    clearInterval(timer);
    if (!slider.matches(':focus-within, :hover') && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      timer = setInterval(() => advance(1), 5000);
    }
  }
  slider.querySelectorAll('[data-step]').forEach(button => {
    button.addEventListener('click', () => advance(Number(button.dataset.step)));
  });
  slider.addEventListener('mouseenter', () => clearInterval(timer));
  slider.addEventListener('focusin', () => clearInterval(timer));
  slider.addEventListener('mouseleave', resume);
  slider.addEventListener('focusout', () => requestAnimationFrame(resume));
  advance(0);
  resume();
}
