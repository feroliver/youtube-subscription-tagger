// Página principal: filtros, orden, búsqueda, edición de tags y estrellas, y actualización desde YouTube.
document.addEventListener('DOMContentLoaded', () => {
    const $ = (id) => document.getElementById(id);
    const container = $('channels-container');
    if (!container) return;

    const cards = Array.from(container.querySelectorAll('.channel-card'));
    const tagFilterList = $('tag-filter-list');
    const ratingFilterList = $('rating-filter-list');
    const searchInput = $('channel-search');
    const sortSelect = $('sort-select');
    const clearTagFiltersButton = $('clear-tag-filters');
    const tagFilterCount = $('tag-filter-count');
    const tagMatchToggle = $('tag-match-toggle');
    const channelCount = $('channel-count');
    const noResults = $('no-results');
    const statusEl = $('refresh-status');
    const refreshButton = $('refresh-button');
    const newChannelsPanel = $('new-channels-panel');
    const newChannelsItems = $('new-channels-items');
    const newChannelsCount = $('new-channels-count');
    const newChannelsEmpty = $('new-channels-empty');
    const newChannelsFilterButton = $('new-channels-filter-button');
    const newChannelsCloseButton = $('new-channels-close-button');

    const NO_TAGS = 'sin-tags';
    const NEW_CHANNELS_KEY = 'ytt-new-channels';
    let uniqueTags = window.uniqueTags || [];

    // Estado de los filtros. Se refleja en la dirección de la página (?tags=…&estrellas=…)
    // para que sobreviva a una recarga y se pueda guardar como favorito del navegador.
    const state = { include: [], exclude: [], mode: 'y', ratings: [], q: '', sort: 'estrellas', onlyNew: false };
    let newChannelIds = new Set();

    // --- Utilidades ---------------------------------------------------------

    function escapeHtml(text) {
        return String(text ?? '')
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;')
            .replaceAll("'", '&#39;');
    }

    function tagColor(tag) {
        return (window.tagColors && window.tagColors[tag]) || window.DEFAULT_TAG_COLOR || '#cccccc';
    }

    let statusTimer = null;
    function showStatus(text, kind = '', hideAfterMs = 6000) {
        if (!statusEl) return;
        clearTimeout(statusTimer);
        statusEl.textContent = text;
        statusEl.className = kind;
        if (hideAfterMs) {
            statusTimer = setTimeout(() => { statusEl.textContent = ''; statusEl.className = ''; }, hideAfterMs);
        }
    }

    function flash(card, ok) {
        card.classList.remove('flash-saved', 'flash-error');
        void card.offsetWidth;
        card.classList.add(ok ? 'flash-saved' : 'flash-error');
        setTimeout(() => card.classList.remove('flash-saved', 'flash-error'), 1200);
    }

    async function postJson(url, body) {
        const response = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body ?? {})
        });
        let result = {};
        try { result = await response.json(); } catch (e) { /* respuesta sin JSON */ }
        if (!response.ok || !result.success) {
            const error = new Error(result.message || `Error ${response.status}`);
            error.reason = result.error_reason;
            throw error;
        }
        return result;
    }

    // --- Índice de búsqueda ------------------------------------------------
    // Leer el DOM de cada tarjeta en cada filtrada es lento con cientos de canales,
    // así que se calcula una vez y se actualiza al cambiar tags o estrellas.

    const cardIndex = new Map();

    function indexCard(card) {
        let tags = [];
        try { tags = JSON.parse(card.dataset.tags || '[]'); } catch (e) { tags = []; }
        const entry = {
            tags,
            rating: parseInt(card.dataset.rating || '0', 10),
            title: card.dataset.title || '',
            // La búsqueda también encuentra texto de las notas
            search: `${card.dataset.title || ''} ${tags.join(' ').toLowerCase()} ${(card.dataset.note || '').toLowerCase()}`
        };
        cardIndex.set(card, entry);
        return entry;
    }

    cards.forEach(indexCard);

    // --- Dirección de la página ↔ estado -----------------------------------

    function splitParam(value) {
        return value ? value.split(',').map(v => v.trim()).filter(Boolean) : [];
    }

    function readUrl() {
        const params = new URLSearchParams(location.search);
        state.include = splitParam(params.get('tags'));
        state.exclude = splitParam(params.get('sin'));
        let savedMode = 'y';
        try { savedMode = localStorage.getItem('tag-match-mode') === 'o' ? 'o' : 'y'; } catch (e) { /* sin localStorage */ }
        state.mode = ['y', 'o'].includes(params.get('modo')) ? params.get('modo') : savedMode;
        state.ratings = splitParam(params.get('estrellas'));
        state.q = params.get('q') || '';
        const sort = params.get('orden');
        state.sort = sortSelect && Array.from(sortSelect.options).some(o => o.value === sort) ? sort : 'estrellas';
    }

    function writeUrl() {
        const params = new URLSearchParams();
        if (state.include.length) params.set('tags', state.include.join(','));
        if (state.exclude.length) params.set('sin', state.exclude.join(','));
        if (state.include.length > 1 && state.mode === 'o') params.set('modo', 'o');
        if (state.ratings.length) params.set('estrellas', state.ratings.join(','));
        if (state.q.trim()) params.set('q', state.q.trim());
        if (state.sort !== 'estrellas') params.set('orden', state.sort);
        const query = params.toString();
        history.replaceState(null, '', query ? `?${query}` : location.pathname);
    }

    // --- Botones de filtro -------------------------------------------------

    function buildTagFilterButtons() {
        if (!tagFilterList) return;
        const special = Array.from(tagFilterList.querySelectorAll('.tag-filter-special'));
        tagFilterList.innerHTML = '';
        special.forEach(button => tagFilterList.appendChild(button));
        uniqueTags.forEach(tag => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'tag-filter';
            button.dataset.tag = tag;
            button.textContent = tag;
            button.style.backgroundColor = tagColor(tag);
            button.style.borderColor = tagColor(tag);
            tagFilterList.appendChild(button);
        });
        // Un tag filtrado que ya no existe (se borró del último canal) deja de filtrar
        const known = new Set([...uniqueTags, NO_TAGS]);
        state.include = state.include.filter(tag => known.has(tag));
        state.exclude = state.exclude.filter(tag => known.has(tag));
    }

    function syncFilterControls() {
        if (tagFilterList) {
            tagFilterList.querySelectorAll('.tag-filter').forEach(button => {
                const tag = button.dataset.tag;
                if (tag === 'all') {
                    button.classList.toggle('selected', !state.include.length && !state.exclude.length);
                    return;
                }
                button.classList.toggle('selected', state.include.includes(tag));
                button.classList.toggle('excluded', state.exclude.includes(tag));
            });
            const active = state.include.length + state.exclude.length;
            tagFilterList.classList.toggle('filtering', active > 0);
            if (clearTagFiltersButton) clearTagFiltersButton.hidden = active === 0;
            if (tagFilterCount) tagFilterCount.textContent = String(active);
        }
        if (tagMatchToggle) {
            // Elegir entre "y" y "o" solo importa con dos o más tags incluidos
            tagMatchToggle.hidden = state.include.length < 2;
            tagMatchToggle.querySelectorAll('.tag-match-option').forEach(button => {
                button.classList.toggle('active', button.dataset.mode === state.mode);
            });
        }
        ratingFilterList?.querySelectorAll('.rating-filter').forEach(button => {
            const rating = button.dataset.rating;
            button.classList.toggle('selected', rating === 'any' ? !state.ratings.length : state.ratings.includes(rating));
        });
        if (searchInput && searchInput.value !== state.q) {
            searchInput.value = state.q;
            searchInput.dispatchEvent(new Event('sync-clear-button'));
        }
        if (sortSelect) sortSelect.value = state.sort;
    }

    // --- Filtrar y ordenar -------------------------------------------------

    function applyFilters() {
        const query = state.q.toLowerCase().trim();
        let visible = 0;

        cards.forEach(card => {
            const entry = cardIndex.get(card) || indexCard(card);
            const hasTag = (tag) => (tag === NO_TAGS ? entry.tags.length === 0 : entry.tags.includes(tag));

            let show = true;
            if (state.include.length) {
                show = state.mode === 'o' ? state.include.some(hasTag) : state.include.every(hasTag);
            }
            if (show && state.exclude.length) show = !state.exclude.some(hasTag);
            if (show && state.ratings.length) show = state.ratings.includes(String(entry.rating));
            if (show && query) show = entry.search.includes(query);
            if (show && state.onlyNew) show = newChannelIds.has(card.dataset.channelId);

            card.classList.toggle('hidden', !show);
            if (show) visible++;
        });

        if (channelCount) channelCount.textContent = String(visible);
        if (noResults) noResults.hidden = visible > 0 || cards.length === 0;
        updateNewChannelsProgress();
        writeUrl();
    }

    const byTitle = (a, b) => cardIndex.get(a).title.localeCompare(cardIndex.get(b).title, 'es', { sensitivity: 'base' });
    // Fechas ISO: se comparan como texto. Las tarjetas sin fecha van siempre al final.
    const byDate = (attr, newestFirst) => (a, b) => {
        const da = a.dataset[attr];
        const dbb = b.dataset[attr];
        if (!da || !dbb) return (!da) - (!dbb) || byTitle(a, b);
        if (da === dbb) return byTitle(a, b);
        return (da < dbb ? -1 : 1) * (newestFirst ? -1 : 1);
    };
    const comparators = {
        estrellas: (a, b) => cardIndex.get(b).rating - cardIndex.get(a).rating || byTitle(a, b),
        nombre: byTitle,
        activos: byDate('lastVideo', true),
        inactivos: byDate('lastVideo', false),
        recientes: byDate('added', true)
    };

    function applySort() {
        const sorted = [...cards].sort(comparators[state.sort] || comparators.estrellas);
        const fragment = document.createDocumentFragment();
        sorted.forEach(card => fragment.appendChild(card));
        container.appendChild(fragment);
    }

    function update({ sort = false } = {}) {
        syncFilterControls();
        if (sort) applySort();
        applyFilters();
    }

    function clearAllFilters() {
        Object.assign(state, { include: [], exclude: [], ratings: [], q: '', onlyNew: false });
        syncNewChannelsFilterButton();
        update();
    }

    // --- Eventos de filtros ------------------------------------------------

    // Cada click en un tag avanza: incluir ✓ → excluir ✕ → sin filtro.
    // Con click derecho (backwards) va directo a excluir.
    function cycleTag(tag, backwards) {
        const included = state.include.includes(tag);
        const excluded = state.exclude.includes(tag);
        state.include = state.include.filter(t => t !== tag);
        state.exclude = state.exclude.filter(t => t !== tag);
        if (backwards) {
            if (!excluded) state.exclude.push(tag);
        } else if (!included && !excluded) {
            state.include.push(tag);
        } else if (included) {
            state.exclude.push(tag);
        }
        update();
    }

    tagFilterList?.addEventListener('click', (event) => {
        const button = event.target.closest('.tag-filter');
        if (!button) return;
        if (button.dataset.tag === 'all') {
            state.include = [];
            state.exclude = [];
            update();
        } else {
            cycleTag(button.dataset.tag, false);
        }
    });

    tagFilterList?.addEventListener('contextmenu', (event) => {
        const button = event.target.closest('.tag-filter');
        if (!button || button.dataset.tag === 'all') return;
        event.preventDefault();
        cycleTag(button.dataset.tag, true);
    });

    tagMatchToggle?.addEventListener('click', (event) => {
        const button = event.target.closest('.tag-match-option');
        if (!button) return;
        state.mode = button.dataset.mode === 'o' ? 'o' : 'y';
        try { localStorage.setItem('tag-match-mode', state.mode); } catch (e) { /* ignorar */ }
        update();
    });

    clearTagFiltersButton?.addEventListener('click', () => {
        state.include = [];
        state.exclude = [];
        update();
    });

    ratingFilterList?.addEventListener('click', (event) => {
        const button = event.target.closest('.rating-filter');
        if (!button) return;
        const rating = button.dataset.rating;
        if (rating === 'any') {
            state.ratings = [];
        } else if (state.ratings.includes(rating)) {
            state.ratings = state.ratings.filter(r => r !== rating);
        } else {
            state.ratings.push(rating);
        }
        update();
    });

    if (searchInput) {
        let searchTimer = null;
        searchInput.addEventListener('input', () => {
            clearTimeout(searchTimer);
            searchTimer = setTimeout(() => {
                state.q = searchInput.value;
                applyFilters();
            }, 120);
        });
    }

    sortSelect?.addEventListener('change', () => {
        state.sort = sortSelect.value;
        update({ sort: true });
    });

    $('reset-filters-button')?.addEventListener('click', clearAllFilters);

    // Atajos de teclado: "/" va al buscador; Esc lo limpia o sale de él
    document.addEventListener('keydown', (event) => {
        const typing = event.target instanceof Element
            && event.target.closest('input, textarea, select, [contenteditable="true"]');
        if (event.key === '/' && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
            event.preventDefault();
            searchInput?.focus();
            searchInput?.select();
        } else if (event.key === 'Escape' && event.target === searchInput) {
            if (searchInput.value) {
                searchInput.value = '';
                searchInput.dispatchEvent(new Event('input', { bubbles: true }));
                searchInput.dispatchEvent(new Event('sync-clear-button'));
            } else {
                searchInput.blur();
            }
        }
    });

    // Botón ✕ para limpiar el buscador
    document.querySelectorAll('.input-with-clear').forEach(wrapper => {
        const input = wrapper.querySelector('input');
        const clearButton = wrapper.querySelector('.input-clear-button');
        if (!input || !clearButton) return;
        const sync = () => { clearButton.hidden = !input.value; };
        sync();
        input.addEventListener('input', sync);
        input.addEventListener('sync-clear-button', sync);
        clearButton.addEventListener('click', () => {
            input.value = '';
            sync();
            input.focus();
            input.dispatchEvent(new Event('input', { bubbles: true }));
        });
    });

    // --- Tags en las tarjetas ----------------------------------------------

    function renderCardTags(card, tags) {
        const box = card.querySelector('.card-tags');
        if (!box) return;
        box.innerHTML = tags.map(tag => `
            <span class="tag-chip" style="background-color: ${tagColor(tag)};" data-tag="${escapeHtml(tag)}">${escapeHtml(tag)}<button type="button" class="tag-chip-remove" title="Quitar «${escapeHtml(tag)}»" aria-label="Quitar ${escapeHtml(tag)}">×</button></span>
        `).join('') + '<button type="button" class="tag-add-button" title="Agregar tags">+ tag</button>'
            + `<button type="button" class="note-button" title="${card.dataset.note ? 'Editar la nota' : 'Agregar una nota'}" aria-label="Nota">✎</button>`;
    }

    // --- Notas ---------------------------------------------------------------

    function renderNote(card) {
        let noteEl = card.querySelector('.channel-note');
        const note = card.dataset.note || '';
        if (!note) {
            noteEl?.remove();
        } else {
            if (!noteEl) {
                noteEl = document.createElement('p');
                noteEl.className = 'channel-note';
                noteEl.title = 'Click para editar la nota';
                card.querySelector('.card-tags').after(noteEl);
            }
            noteEl.textContent = note;
        }
        const button = card.querySelector('.note-button');
        if (button) button.title = note ? 'Editar la nota' : 'Agregar una nota';
    }

    function openNoteEditor(card) {
        if (card.querySelector('.note-editor')) return;
        const editor = document.createElement('textarea');
        editor.className = 'note-editor';
        editor.rows = 2;
        editor.maxLength = 2000;
        editor.placeholder = 'Una nota sobre el canal (Enter guarda, Esc cancela)';
        editor.value = card.dataset.note || '';
        card.querySelector('.channel-note')?.remove();
        card.querySelector('.card-tags').after(editor);
        card.classList.add('is-editing');
        editor.focus();

        let closed = false;
        const close = async (save) => {
            if (closed) return;
            closed = true;
            card.classList.remove('is-editing');
            const value = editor.value.trim();
            editor.remove();
            const previous = card.dataset.note || '';
            if (!save || value === previous) {
                renderNote(card);
                return;
            }
            card.dataset.note = value;
            renderNote(card);
            try {
                await postJson(`/api/notas/${encodeURIComponent(card.dataset.channelId)}`, { nota: value });
                indexCard(card);
                flash(card, true);
            } catch (error) {
                card.dataset.note = previous;
                renderNote(card);
                flash(card, false);
                showStatus(`No se pudo guardar la nota: ${error.message}`, 'error');
            }
        };
        editor.addEventListener('keydown', (event) => {
            if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); close(true); }
            if (event.key === 'Escape') { event.preventDefault(); close(false); }
        });
        editor.addEventListener('blur', () => close(true));
    }

    function setUniqueTags(tags) {
        uniqueTags = tags || [];
        buildTagFilterButtons();
        syncFilterControls();
    }

    async function saveCardTags(card, tags) {
        const previous = cardIndex.get(card)?.tags || [];
        renderCardTags(card, tags);  // se muestra al instante; si falla se vuelve atrás
        try {
            const result = await postJson(`/api/tags/${encodeURIComponent(card.dataset.channelId)}`, { tags });
            window.tagColors = result.tag_colors || window.tagColors;
            card.dataset.tags = JSON.stringify(result.tags);
            indexCard(card);
            renderCardTags(card, result.tags);
            setUniqueTags(result.unique_tags);
            applyFilters();
            flash(card, true);
        } catch (error) {
            console.error('Error guardando tags:', error);
            renderCardTags(card, previous);
            flash(card, false);
            showStatus(`No se pudieron guardar los tags: ${error.message}`, 'error');
        }
    }

    function openTagEditor(card, addButton) {
        const editor = document.createElement('span');
        editor.className = 'tag-editor';
        editor.innerHTML = '<input type="text" class="tag-add-input" placeholder="tags, separados por coma" aria-label="Agregar tags">';
        addButton.replaceWith(editor);
        card.classList.add('is-editing');
        const input = editor.querySelector('input');
        TagInput.attach(input, () => uniqueTags);
        input.focus();

        let closed = false;
        const close = (save) => {
            if (closed) return;
            closed = true;
            card.classList.remove('is-editing');
            const typed = input.value.split(',').map(t => t.trim()).filter(Boolean);
            const current = cardIndex.get(card)?.tags || [];
            if (save && typed.length) {
                saveCardTags(card, [...current, ...typed]);
            } else {
                renderCardTags(card, current);
            }
        };
        input.addEventListener('keydown', (event) => {
            if (event.key === 'Enter') { event.preventDefault(); close(true); }
            if (event.key === 'Escape') { event.preventDefault(); close(false); }
        });
        input.addEventListener('blur', () => setTimeout(() => close(true), 160));
    }

    container.addEventListener('click', (event) => {
        const card = event.target.closest('.channel-card');
        if (!card) return;

        const removeButton = event.target.closest('.tag-chip-remove');
        if (removeButton) {
            const tag = removeButton.closest('.tag-chip').dataset.tag;
            saveCardTags(card, (cardIndex.get(card)?.tags || []).filter(t => t !== tag));
            return;
        }

        if (event.target.closest('.note-button, .channel-note')) {
            openNoteEditor(card);
            return;
        }

        const addButton = event.target.closest('.tag-add-button');
        if (addButton) {
            openTagEditor(card, addButton);
            return;
        }

        const star = event.target.closest('.star');
        const clearRating = event.target.closest('.clear-rating');
        if (star || clearRating) {
            saveRating(card, star ? parseInt(star.dataset.value, 10) : null);
        }
    });

    // --- Estrellas ---------------------------------------------------------

    function renderStars(card, rating) {
        const value = rating || 0;
        card.querySelectorAll('.rating-stars .star').forEach(star => {
            star.classList.toggle('filled', parseInt(star.dataset.value, 10) <= value);
        });
        const clear = card.querySelector('.clear-rating');
        if (clear) clear.hidden = value === 0;
    }

    async function saveRating(card, rating) {
        const previous = cardIndex.get(card)?.rating || 0;
        renderStars(card, rating);
        try {
            const result = await postJson(`/api/rating/${encodeURIComponent(card.dataset.channelId)}`, { rating });
            card.dataset.rating = String(result.rating ?? 0);
            indexCard(card);
            applyFilters();
            flash(card, true);
        } catch (error) {
            console.error('Error guardando estrellas:', error);
            renderStars(card, previous);
            flash(card, false);
            showStatus(`No se pudo guardar la calificación: ${error.message}`, 'error');
        }
    }

    // --- Actualizar desde YouTube ------------------------------------------

    refreshButton?.addEventListener('click', async () => {
        refreshButton.disabled = true;
        showStatus('Consultando tus suscripciones en YouTube…', '', 0);
        try {
            const result = await postJson('/refresh_from_youtube');
            // Se recarga la página para mostrar la lista nueva tal cual la arma el servidor;
            // el panel de canales nuevos se reconstruye después de recargar.
            try {
                sessionStorage.setItem(NEW_CHANNELS_KEY, JSON.stringify({
                    ids: result.new_channel_ids || [],
                    message: result.message
                }));
            } catch (e) { /* sin sessionStorage: se recarga igual */ }
            location.reload();
        } catch (error) {
            console.error('Error actualizando suscripciones:', error);
            showStatus(error.message, error.reason === 'quotaExceeded' ? 'quota-warning' : 'error', 0);
            refreshButton.disabled = false;
        }
    });

    // --- Panel "Canales nuevos" --------------------------------------------

    function cardById(channelId) {
        return container.querySelector(`.channel-card[data-channel-id="${CSS.escape(channelId)}"]`);
    }

    function renderNewChannelsPanel() {
        if (!newChannelsPanel || !newChannelsItems) return;
        const newCards = [...newChannelIds].map(cardById).filter(Boolean)
            .sort((a, b) => byTitle(a, b));

        newChannelsItems.innerHTML = newCards.map(card => {
            const title = card.querySelector('h3 a')?.textContent.trim() || '';
            const thumbnail = card.querySelector('.thumbnail')?.getAttribute('src') || '';
            return `
                <li><button type="button" class="new-channel-chip" data-channel-id="${escapeHtml(card.dataset.channelId)}" title="Ir a ${escapeHtml(title)}">
                    <img src="${escapeHtml(thumbnail)}" alt="" class="new-channel-chip-thumb">
                    <span class="new-channel-chip-title">${escapeHtml(title)}</span>
                    <span class="new-channel-chip-done" title="Ya tiene tags o estrellas" aria-label="Ya tiene tags o estrellas">✓</span>
                </button></li>`;
        }).join('');

        if (newChannelsCount) newChannelsCount.textContent = String(newCards.length);
        if (newChannelsEmpty) newChannelsEmpty.hidden = newCards.length > 0;
        newChannelsItems.hidden = newCards.length === 0;
        if (newChannelsFilterButton) newChannelsFilterButton.hidden = newCards.length === 0;
        newChannelsPanel.hidden = false;
        updateNewChannelsProgress();
    }

    // Marca con ✓ los canales nuevos que ya tienen tags o estrellas
    function updateNewChannelsProgress() {
        if (!newChannelsItems || newChannelsPanel?.hidden) return;
        newChannelsItems.querySelectorAll('.new-channel-chip').forEach(chip => {
            const card = cardById(chip.dataset.channelId);
            const entry = card && cardIndex.get(card);
            chip.classList.toggle('done', Boolean(entry && (entry.tags.length || entry.rating)));
        });
    }

    function syncNewChannelsFilterButton() {
        if (!newChannelsFilterButton) return;
        newChannelsFilterButton.classList.toggle('active', state.onlyNew);
        newChannelsFilterButton.textContent = state.onlyNew ? 'Ver todos' : 'Ver solo nuevos';
    }

    function revealCard(channelId) {
        const card = cardById(channelId);
        if (!card) return;
        if (card.classList.contains('hidden')) clearAllFilters();
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.classList.remove('flash-highlight');
        void card.offsetWidth;
        card.classList.add('flash-highlight');
        setTimeout(() => card.classList.remove('flash-highlight'), 2000);
    }

    newChannelsItems?.addEventListener('click', (event) => {
        const chip = event.target.closest('.new-channel-chip');
        if (chip) revealCard(chip.dataset.channelId);
    });

    newChannelsFilterButton?.addEventListener('click', () => {
        if (!newChannelIds.size) return;
        const turnOn = !state.onlyNew;
        if (turnOn) clearAllFilters();
        state.onlyNew = turnOn;
        syncNewChannelsFilterButton();
        applyFilters();
    });

    newChannelsCloseButton?.addEventListener('click', () => {
        newChannelsPanel.hidden = true;
        if (state.onlyNew) {
            state.onlyNew = false;
            syncNewChannelsFilterButton();
            applyFilters();
        }
    });

    function restoreRefreshResult() {
        let saved = null;
        try {
            saved = JSON.parse(sessionStorage.getItem(NEW_CHANNELS_KEY) || 'null');
            sessionStorage.removeItem(NEW_CHANNELS_KEY);
        } catch (e) { saved = null; }
        if (!saved) return;
        if (saved.message) showStatus(saved.message, 'success', 10000);
        newChannelIds = new Set(saved.ids || []);
        renderNewChannelsPanel();
    }

    // --- Arranque ----------------------------------------------------------

    readUrl();
    buildTagFilterButtons();
    restoreRefreshResult();
    update({ sort: state.sort !== 'estrellas' });
});
