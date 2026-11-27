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

// Edición de rating y tags directamente en la tabla, como en la pantalla principal.
(function () {
    const table = document.querySelector('.cleanup-page');
    if (!table) return;

    function tagColor(tag) {
        return (window.tagColors && window.tagColors[tag]) || window.DEFAULT_TAG_COLOR || '#cccccc';
    }

    function escapeHtml(text) {
        return String(text ?? '')
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;')
            .replaceAll("'", '&#39;');
    }

    function flash(cell, ok) {
        cell.classList.add(ok ? 'cell-saved' : 'cell-error');
        setTimeout(() => cell.classList.remove('cell-saved', 'cell-error'), 1200);
    }

    function renderStars(container, rating) {
        const value = Number.isInteger(rating) ? rating : 0;
        container.querySelectorAll('.star').forEach(star => {
            star.classList.toggle('filled', parseInt(star.dataset.value, 10) <= value);
        });
        const clear = container.querySelector('.clear-rating');
        if (clear) clear.hidden = value === 0;
    }

    function renderTags(cell, tags) {
        cell.dataset.tags = tags.join(', ');
        const display = cell.querySelector('.cleanup-tags-display');
        display.innerHTML = tags.length
            ? tags.map(tag => `<span class="tag-display" style="background-color: ${tagColor(tag)};">${escapeHtml(tag)}</span>`).join('')
            : '<span class="cleanup-muted">sin tags</span>';
    }

    async function saveRating(container, value) {
        const channelId = container.dataset.channelId;
        const cell = container.closest('td');
        try {
            const response = await fetch(`/api/rating/${channelId}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ rating: value })
            });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.message || 'Error');
            renderStars(container, result.rating);
            flash(cell, true);
        } catch (error) {
            console.error('Error guardando rating:', error);
            flash(cell, false);
        }
    }

    async function saveTags(cell, value) {
        const channelId = cell.dataset.channelId;
        try {
            const response = await fetch(`/api/tags/${channelId}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tags: value })
            });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.message || 'Error');
            window.tagColors = result.tag_colors || window.tagColors;
            window.uniqueTags = result.unique_tags || window.uniqueTags;
            renderTags(cell, result.tags || []);
            flash(cell, true);
        } catch (error) {
            console.error('Error guardando tags:', error);
            renderTags(cell, (cell.dataset.tags || '').split(',').map(t => t.trim()).filter(Boolean));
            flash(cell, false);
        }
    }

    function openTagEditor(cell) {
        if (cell.querySelector('input')) return;
        const original = cell.dataset.tags || '';
        const display = cell.querySelector('.cleanup-tags-display');
        display.hidden = true;

        const input = document.createElement('input');
        input.type = 'text';
        input.className = 'cleanup-tags-input';
        input.value = original;
        input.placeholder = 'tags separados por coma';
        cell.appendChild(input);
        if (window.TagInput) TagInput.attach(input, () => window.uniqueTags || []);
        input.focus();
        input.select();

        let closed = false;
        const close = (save) => {
            if (closed) return;
            closed = true;
            const value = input.value.trim();
            input.remove();
            display.hidden = false;
            if (save && value !== original) saveTags(cell, value);
        };

        input.addEventListener('keydown', (event) => {
            if (event.key === 'Enter') { event.preventDefault(); close(true); }
            if (event.key === 'Escape') { event.preventDefault(); close(false); }
        });
        // Espera un instante: un click en la lista de sugerencias no debe cerrar el editor
        input.addEventListener('blur', () => setTimeout(() => close(true), 160));
    }

    table.addEventListener('click', (event) => {
        const star = event.target.closest('.star');
        const clear = event.target.closest('.clear-rating');
        const stars = event.target.closest('.rating-stars');
        if (stars && (star || clear)) {
            saveRating(stars, star ? parseInt(star.dataset.value, 10) : null);
            return;
        }

        const tagsCell = event.target.closest('.cleanup-tags-cell');
        if (tagsCell) openTagEditor(tagsCell);
    });
})();

// Borrar definitivamente un canal archivado (pide un segundo click para confirmar).
(function () {
    const table = document.getElementById('archived-table');
    if (!table) return;

    table.addEventListener('click', async (event) => {
        const button = event.target.closest('.archived-delete');
        if (!button) return;
        if (!button.dataset.confirming) {
            button.dataset.confirming = '1';
            button.textContent = '¿Seguro? Click de nuevo';
            setTimeout(() => {
                if (button.isConnected) {
                    delete button.dataset.confirming;
                    button.textContent = 'Borrar';
                }
            }, 4000);
            return;
        }
        const row = button.closest('tr');
        button.disabled = true;
        try {
            const response = await fetch(`/api/canales/${encodeURIComponent(row.dataset.channelId)}/borrar`, { method: 'POST' });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.message || 'Error');
            row.remove();
        } catch (error) {
            console.error('No se pudo borrar el canal archivado', error);
            button.disabled = false;
            button.textContent = 'Error, reintentar';
        }
    });
})();

// Desuscribirse de un canal en YouTube (pide un segundo click para confirmar).
(function () {
    const page = document.querySelector('.cleanup-page');
    const message = document.getElementById('unsubscribe-message');
    const permissionNotice = document.getElementById('permission-notice');
    if (!page) return;

    function resetButton(button) {
        delete button.dataset.confirming;
        button.disabled = false;
        button.textContent = 'Desuscribirme';
    }

    page.addEventListener('click', async (event) => {
        const button = event.target.closest('.unsubscribe-button');
        if (!button) return;

        if (!button.dataset.confirming) {
            button.dataset.confirming = '1';
            button.textContent = '¿Seguro? Click de nuevo';
            setTimeout(() => { if (button.isConnected && !button.disabled) resetButton(button); }, 4000);
            return;
        }

        button.disabled = true;
        button.textContent = 'Desuscribiendo…';
        try {
            const response = await fetch(`/api/desuscribir/${encodeURIComponent(button.dataset.channelId)}`, { method: 'POST' });
            const result = await response.json();
            if (result.needs_permission) {
                resetButton(button);
                permissionNotice.hidden = false;
                permissionNotice.scrollIntoView({ behavior: 'smooth', block: 'center' });
                return;
            }
            if (!response.ok || !result.success) throw new Error(result.message || `Error ${response.status}`);
            const row = button.closest('tr');
            row.classList.add('row-removed');
            setTimeout(() => row.remove(), 400);
            message.textContent = `«${button.dataset.title}»: ${result.message}`;
            message.className = 'notice notice-success';
            message.hidden = false;
        } catch (error) {
            console.error('No se pudo desuscribir', error);
            resetButton(button);
            message.textContent = `No se pudo desuscribir de «${button.dataset.title}»: ${error.message}`;
            message.className = 'notice notice-error';
            message.hidden = false;
        }
    });
})();
