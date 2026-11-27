// Modo de tagueo rápido: recorre de a uno los canales sin tags.
(function () {
    const dataNode = document.getElementById('tagger-data');
    if (!dataNode) return;

    let channels = [];
    try {
        channels = JSON.parse(dataNode.textContent || '[]');
    } catch (error) {
        console.error('No se pudo parsear tagger-data', error);
    }

    const card = document.getElementById('tagger-card');
    const emptyState = document.getElementById('tagger-empty');
    const thumbnail = document.getElementById('tagger-thumbnail');
    const titleEl = document.getElementById('tagger-title');
    const linkEl = document.getElementById('tagger-link');
    const starsEl = document.getElementById('tagger-stars');
    const clearRatingEl = document.getElementById('tagger-clear-rating');
    const selectedEl = document.getElementById('tagger-selected');
    const inputEl = document.getElementById('tagger-input');
    const saveButton = document.getElementById('tagger-save');
    const skipButton = document.getElementById('tagger-skip');
    const popularList = document.getElementById('tagger-popular-list');
    const positionEl = document.getElementById('tagger-position');
    const totalEl = document.getElementById('tagger-total');
    const doneEl = document.getElementById('tagger-done');
    const progressFill = document.getElementById('tagger-progress-fill');
    const statusEl = document.getElementById('refresh-status');

    const aboutEl = document.getElementById('tagger-about');
    const suggestionsBox = document.getElementById('tagger-suggestions');
    const suggestionList = document.getElementById('tagger-suggestion-list');
    const similarEl = document.getElementById('tagger-similar');
    const suggestStatus = document.getElementById('tagger-suggest-status');

    // Tags sugeridos y descripción de cada canal (se cargan después de mostrar la página)
    let suggestions = {};
    let abouts = {};

    let index = 0;
    let doneCount = 0;
    let selectedTags = [];

    function currentChannel() {
        return channels[index] || null;
    }

    function getTagColor(tag) {
        return (window.tagColors && window.tagColors[tag]) || window.DEFAULT_TAG_COLOR || '#cccccc';
    }

    function showStatus(text, kind) {
        statusEl.textContent = text;
        statusEl.className = kind || '';
        if (text) {
            setTimeout(() => {
                if (statusEl.textContent === text) {
                    statusEl.textContent = '';
                    statusEl.className = '';
                }
            }, 4000);
        }
    }

    function renderSelected() {
        selectedEl.innerHTML = '';
        if (!selectedTags.length) {
            const hint = document.createElement('span');
            hint.className = 'tagger-selected-empty';
            hint.textContent = 'Sin tags todavía. Elegí abajo o escribí.';
            selectedEl.appendChild(hint);
        } else {
            selectedTags.forEach(tag => {
                const chip = document.createElement('button');
                chip.type = 'button';
                chip.className = 'tagger-selected-tag';
                chip.dataset.tag = tag;
                chip.style.backgroundColor = getTagColor(tag);
                chip.title = 'Quitar tag';
                chip.textContent = tag;
                const x = document.createElement('span');
                x.className = 'tagger-selected-remove';
                x.textContent = '✕';
                chip.appendChild(x);
                selectedEl.appendChild(chip);
            });
        }

        popularList.querySelectorAll('.tagger-tag-option').forEach(button => {
            button.classList.toggle('selected', selectedTags.includes(button.dataset.tag));
        });
        saveButton.disabled = selectedTags.length === 0;
    }

    function renderStars(rating) {
        const value = Number.isInteger(rating) ? rating : 0;
        starsEl.querySelectorAll('.star').forEach(star => {
            star.classList.toggle('filled', parseInt(star.dataset.value, 10) <= value);
        });
        clearRatingEl.hidden = value === 0;
    }

    function renderProgress() {
        const total = channels.length;
        positionEl.textContent = total ? String(index + 1) : '0';
        totalEl.textContent = String(total);
        doneEl.textContent = String(doneCount);
        const pct = total ? (doneCount / total) * 100 : 0;
        // Sin redondear: con cientos de canales, un guardado igual mueve la barra
        progressFill.style.width = `${Math.min(pct, 100).toFixed(2)}%`;
    }

    function render() {
        const channel = currentChannel();
        if (!channel) {
            card.hidden = true;
            emptyState.hidden = false;
            renderProgress();
            return;
        }

        emptyState.hidden = true;
        card.hidden = false;
        thumbnail.src = channel.thumbnail_url || '';
        thumbnail.alt = `Miniatura de ${channel.title}`;
        titleEl.textContent = channel.title;
        linkEl.href = `https://www.youtube.com/channel/${channel.channel_id}`;
        selectedTags = Array.isArray(channel.tags) ? [...channel.tags] : [];
        inputEl.value = '';
        renderSelected();
        renderStars(channel.rating);
        renderProgress();
        renderSuggestions();
        inputEl.focus();
    }

    function renderSuggestions() {
        const channel = currentChannel();
        if (!channel || !suggestionsBox) return;
        const about = abouts[channel.channel_id] || '';
        aboutEl.textContent = about.length >= 400 ? `${about}…` : about;
        aboutEl.hidden = !about;

        const proposal = suggestions[channel.channel_id];
        const pending = (proposal?.tags || []).filter(item =>
            !selectedTags.some(tag => tag.toLowerCase() === item.tag.toLowerCase()));
        suggestionsBox.hidden = !pending.length;
        if (!pending.length) return;
        suggestionList.innerHTML = '';
        pending.forEach(item => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'tagger-tag-option tagger-suggestion';
            button.dataset.tag = item.tag;
            button.style.backgroundColor = getTagColor(item.tag);
            button.title = `Click para agregar · ${Math.round(item.score * 100)}% de los canales parecidos lo tienen`;
            button.textContent = `+ ${item.tag} `;
            const score = document.createElement('span');
            score.className = 'tagger-tag-count';
            score.textContent = `${Math.round(item.score * 100)}%`;
            button.appendChild(score);
            suggestionList.appendChild(button);
        });
        similarEl.textContent = proposal.similar?.length ? `Se parece a: ${proposal.similar.join(', ')}` : '';
    }

    function setSuggestStatus(text, kind) {
        if (!suggestStatus) return;
        suggestStatus.textContent = text || '';
        suggestStatus.className = `update-status ${kind || ''}`;
        suggestStatus.hidden = !text;
    }

    // Primero se leen de YouTube las descripciones que falten (1 unidad cada 50 canales, solo la primera vez)
    async function loadSuggestions() {
        try {
            setSuggestStatus('Preparando sugerencias de tags…', 'is-loading');
            const fetched = await fetch('/api/canales/descripciones', { method: 'POST' });
            if (!fetched.ok) {
                const result = await fetched.json().catch(() => ({}));
                console.warn('No se pudieron leer descripciones:', result.message);
            }
            const response = await fetch('/api/sugerencias');
            const result = await response.json();
            suggestions = result.suggestions || {};
            abouts = result.about || {};
            setSuggestStatus('');
            renderSuggestions();
        } catch (error) {
            console.error('No se pudieron cargar las sugerencias', error);
            setSuggestStatus('No se pudieron cargar las sugerencias de tags.', 'is-error');
        }
    }

    suggestionList?.addEventListener('click', (event) => {
        const button = event.target.closest('.tagger-suggestion');
        if (!button) return;
        addTag(button.dataset.tag);
        renderSuggestions();
        inputEl.focus();
    });

    function addTag(tag) {
        const clean = (tag || '').trim();
        if (!clean) return;
        if (!selectedTags.some(t => t.toLowerCase() === clean.toLowerCase())) {
            selectedTags.push(clean);
        }
        renderSelected();
        renderSuggestions();
    }

    function removeTag(tag) {
        selectedTags = selectedTags.filter(t => t !== tag);
        renderSelected();
        renderSuggestions();
    }

    function addTagsFromInput() {
        inputEl.value.split(',').forEach(addTag);
        inputEl.value = '';
    }

    function goTo(nextIndex) {
        if (!channels.length) return;
        index = Math.min(Math.max(nextIndex, 0), channels.length - 1);
        render();
    }

    async function saveAndNext() {
        addTagsFromInput();
        const channel = currentChannel();
        if (!channel || !selectedTags.length) return;

        saveButton.disabled = true;
        try {
            const response = await fetch(`/api/tags/${channel.channel_id}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tags: selectedTags.join(', ') })
            });
            const result = await response.json();
            if (!response.ok || !result.success) {
                throw new Error(result.message || 'No se pudieron guardar los tags.');
            }

            window.tagColors = result.tag_colors || window.tagColors;
            window.uniqueTags = result.unique_tags || window.uniqueTags;
            channel.tags = result.tags || selectedTags;
            doneCount += 1;
            showStatus(`Guardado: ${channel.title} → ${channel.tags.join(', ')}`, 'success');

            if (index < channels.length - 1) {
                goTo(index + 1);
            } else {
                render();
            }
        } catch (error) {
            console.error('Error guardando tags:', error);
            showStatus(`Error: ${error.message}`, 'error');
            saveButton.disabled = false;
        }
    }

    async function setRating(value) {
        const channel = currentChannel();
        if (!channel) return;
        try {
            const response = await fetch(`/api/rating/${channel.channel_id}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ rating: value })
            });
            const result = await response.json();
            if (!response.ok || !result.success) {
                throw new Error(result.message || 'No se pudo guardar el rating.');
            }
            channel.rating = result.rating;
            renderStars(result.rating);
        } catch (error) {
            console.error('Error guardando rating:', error);
            showStatus(`Error: ${error.message}`, 'error');
        }
    }

    popularList.addEventListener('click', (event) => {
        const button = event.target.closest('.tagger-tag-option');
        if (!button) return;
        const tag = button.dataset.tag;
        if (selectedTags.includes(tag)) {
            removeTag(tag);
        } else {
            addTag(tag);
        }
        inputEl.focus();
    });

    selectedEl.addEventListener('click', (event) => {
        const chip = event.target.closest('.tagger-selected-tag');
        if (chip) removeTag(chip.dataset.tag);
    });

    starsEl.addEventListener('click', (event) => {
        const star = event.target.closest('.star');
        if (star) {
            setRating(parseInt(star.dataset.value, 10));
            return;
        }
        if (event.target.closest('#tagger-clear-rating')) {
            setRating(null);
        }
    });

    saveButton.addEventListener('click', saveAndNext);
    skipButton.addEventListener('click', () => goTo(index + 1));

    // Sugerencias de tags existentes mientras se escribe (se registra antes del manejador de Enter)
    if (window.TagInput) TagInput.attach(inputEl, () => window.uniqueTags || []);

    inputEl.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            if (inputEl.value.trim()) {
                addTagsFromInput();
            } else {
                saveAndNext();
            }
        } else if (event.key === ',') {
            event.preventDefault();
            addTagsFromInput();
        }
    });

    document.addEventListener('keydown', (event) => {
        if (event.target === inputEl) return;
        if (event.key === 'ArrowRight') goTo(index + 1);
        if (event.key === 'ArrowLeft') goTo(index - 1);
    });

    render();
    if (channels.length) loadSuggestions();
})();
