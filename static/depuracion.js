// Página de depuración: dispara el relevamiento de actividad y sigue su progreso.
(function () {
    const surveyButton = document.getElementById('survey-button');
    const surveyMissingButton = document.getElementById('survey-missing-button');
    const progressBox = document.getElementById('survey-progress');
    const progressFill = document.getElementById('survey-progress-fill');
    const progressText = document.getElementById('survey-progress-text');
    const errorBox = document.getElementById('survey-error');
    if (!surveyButton) return;

    let polling = null;

    // Fechas ISO a algo legible: "12/03/2026 (hace 8 meses)"
    function humanizeDates() {
        const now = Date.now();
        document.querySelectorAll('.cleanup-date').forEach(el => {
            const iso = el.dataset.iso;
            if (!iso) return;
            const date = new Date(iso);
            if (Number.isNaN(date.getTime())) return;
            const days = Math.floor((now - date.getTime()) / 86400000);
            let ago;
            if (days < 1) ago = 'hoy';
            else if (days < 30) ago = `hace ${days} ${days === 1 ? 'día' : 'días'}`;
            else if (days < 365) {
                const months = Math.floor(days / 30);
                ago = `hace ${months} ${months === 1 ? 'mes' : 'meses'}`;
            } else {
                const years = (days / 365).toFixed(1).replace('.0', '');
                ago = `hace ${years} ${years === '1' ? 'año' : 'años'}`;
            }
            el.textContent = `${date.toLocaleDateString('es-AR')} (${ago})`;
        });
    }

    function showError(message) {
        errorBox.textContent = message;
        errorBox.hidden = !message;
    }

    function renderState(state) {
        const { running, done, total, error } = state;
        progressBox.hidden = !running && !done;
        const pct = total ? Math.min((done / total) * 100, 100) : 0;
        progressFill.style.width = `${pct.toFixed(2)}%`;
        progressText.textContent = running
            ? `Relevando ${done} de ${total} canales…`
            : `Relevados ${done} de ${total} canales.`;
        surveyButton.disabled = running;
        surveyMissingButton.disabled = running;
        if (error) showError(error);
    }

    async function poll() {
        try {
            const response = await fetch('/api/depuracion/estado');
            const data = await response.json();
            const state = data.state || {};
            renderState(state);
            if (!state.running) {
                clearInterval(polling);
                polling = null;
                progressText.textContent = state.error
                    ? `Relevamiento interrumpido en ${state.done} de ${state.total} canales.`
                    : `Listo: ${state.done} canales relevados. Actualizando la lista…`;
                if (!state.error) setTimeout(() => window.location.reload(), 900);
            }
        } catch (error) {
            console.error('Error consultando el estado del relevamiento:', error);
            clearInterval(polling);
            polling = null;
            showError('Se perdió la conexión con la app mientras se relevaba.');
            surveyButton.disabled = false;
            surveyMissingButton.disabled = false;
        }
    }

    async function startSurvey(onlyMissing) {
        showError('');
        surveyButton.disabled = true;
        surveyMissingButton.disabled = true;
        try {
            const response = await fetch('/api/depuracion/relevar', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ only_missing: !!onlyMissing })
            });
            const data = await response.json();
            if (!response.ok || !data.success) {
                throw new Error(data.message || 'No se pudo iniciar el relevamiento.');
            }
            renderState(data.state || {});
            if (!polling) polling = setInterval(poll, 1200);
        } catch (error) {
            console.error('Error iniciando el relevamiento:', error);
            showError(error.message);
            surveyButton.disabled = false;
            surveyMissingButton.disabled = false;
        }
    }

    surveyButton.addEventListener('click', () => startSurvey(false));
    surveyMissingButton.addEventListener('click', () => startSurvey(true));

    humanizeDates();

    // Si el relevamiento ya venía corriendo (por ejemplo, recargaste la página)
    fetch('/api/depuracion/estado')
        .then(r => r.json())
        .then(data => {
            const state = data.state || {};
            if (state.running) {
                renderState(state);
                polling = setInterval(poll, 1200);
            } else if (state.error) {
                showError(state.error);
            }
        })
        .catch(() => { /* la página sigue siendo útil sin el estado */ });
})();
