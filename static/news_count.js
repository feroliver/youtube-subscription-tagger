// Completa la burbuja del botón "News" con la cantidad de videos recientes
// de los canales con el tag "news". Se consulta en segundo plano para no frenar la página.
(function () {
    const badge = document.getElementById('news-count');
    const link = document.getElementById('news-link-button');
    if (!badge || !link) return;

    fetch('/api/news/count')
        .then(response => response.json())
        .then(data => {
            badge.classList.remove('is-loading');
            badge.textContent = String(data.count ?? 0);
            if (!data.success) {
                badge.classList.add('is-error');
                link.title = data.message || 'No se pudo consultar YouTube.';
                if (!data.count) badge.textContent = '!';
            } else if (data.channel_count === 0) {
                link.title = 'No hay canales con el tag news todavía.';
            } else {
                const hours = data.window_hours || 48;
                link.title = `${data.count} videos de las últimas ${hours} h en ${data.channel_count} canales con el tag news`;
            }
        })
        .catch(error => {
            console.error('Error consultando videos de News:', error);
            badge.classList.remove('is-loading');
            badge.classList.add('is-error');
            badge.textContent = '!';
            link.title = 'No se pudo consultar YouTube.';
        });
})();
