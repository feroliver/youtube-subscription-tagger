document.addEventListener('DOMContentLoaded', () => {
    const channelListContainer = document.getElementById('channels-container');
    const tagFilterList = document.getElementById('tag-filter-list');
    const ratingFilterList = document.getElementById('rating-filter-list');
    const allUniqueTagsList = document.getElementById('all-unique-tags-list');
    const channelCountSpan = document.getElementById('channel-count');
    const refreshButton = document.getElementById('refresh-button');
    const refreshStatus = document.getElementById('refresh-status');
    const interactiveTagList = document.getElementById('all-unique-tags-list'); // Referencia a la lista de tags interactiva
    const searchInput = document.getElementById('channel-search');
    const clearTagFiltersButton = document.getElementById('clear-tag-filters');
    const tagFilterCount = document.getElementById('tag-filter-count');
    const tagMatchToggle = document.getElementById('tag-match-toggle');

    // 'and' exige todos los tags elegidos; 'or' alcanza con uno
    let tagMatchMode = 'and';
    try {
        tagMatchMode = localStorage.getItem('tag-match-mode') === 'or' ? 'or' : 'and';
    } catch (e) { /* localStorage puede no estar disponible */ }
    const newChannelsPanel = document.getElementById('new-channels-panel');
    const newChannelsItems = document.getElementById('new-channels-items');
    const newChannelsCount = document.getElementById('new-channels-count');
    const newChannelsEmpty = document.getElementById('new-channels-empty');
    const newChannelsFilterButton = document.getElementById('new-channels-filter-button');
    const newChannelsCloseButton = document.getElementById('new-channels-close-button');

    // Obtener la lista de tags únicos: del DOM si está, o de window.uniqueTags si la sección
    // de edición de tags vive en otra página.
    const uniqueTags = allUniqueTagsList
        ? Array.from(allUniqueTagsList.querySelectorAll('.tag-display')).map(span => span.textContent.trim())
        : (window.uniqueTags || []);

    let newChannelIds = new Set();
    let isNewFilterActive = false;

    // Función para manejar el autocompletado
    function setupTagAutocomplete(inputElement) {
        let currentSuggestion = '';
        let suggestionSpan = null;

        function createSuggestionSpan() {
            if (!suggestionSpan) {
                suggestionSpan = document.createElement('span');
                suggestionSpan.style.position = 'absolute';
                suggestionSpan.style.color = '#999';
                suggestionSpan.style.pointerEvents = 'none';
                inputElement.parentNode.style.position = 'relative';
                inputElement.parentNode.appendChild(suggestionSpan);
            }
        }

        function updateSuggestion() {
            const inputValue = inputElement.value;
            const lastTag = inputValue.split(',').pop().trim();
            
            if (lastTag) {
                const matchingTag = uniqueTags.find(tag => 
                    tag.toLowerCase().startsWith(lastTag.toLowerCase()) && 
                    tag.toLowerCase() !== lastTag.toLowerCase()
                );

                if (matchingTag) {
                    createSuggestionSpan();
                    currentSuggestion = matchingTag;
                    suggestionSpan.textContent = inputValue.slice(0, -lastTag.length) + matchingTag;
                    suggestionSpan.style.left = inputElement.offsetLeft + 'px';
                    suggestionSpan.style.top = inputElement.offsetTop + 'px';
                    suggestionSpan.style.padding = window.getComputedStyle(inputElement).padding;
                    suggestionSpan.style.font = window.getComputedStyle(inputElement).font;
                    suggestionSpan.style.display = 'block';
                } else {
                    if (suggestionSpan) {
                        suggestionSpan.style.display = 'none';
                    }
                    currentSuggestion = '';
                }
            } else {
                if (suggestionSpan) {
                    suggestionSpan.style.display = 'none';
                }
                currentSuggestion = '';
            }
        }

        function acceptSuggestion() {
            if (currentSuggestion) {
                const inputValue = inputElement.value;
                const lastTag = inputValue.split(',').pop().trim();
                inputElement.value = inputValue.slice(0, -lastTag.length) + currentSuggestion;
                if (suggestionSpan) {
                    suggestionSpan.style.display = 'none';
                }
                currentSuggestion = '';
            }
        }

        inputElement.addEventListener('input', updateSuggestion);
        inputElement.addEventListener('keydown', (e) => {
            if (e.key === 'Tab' && currentSuggestion) {
                e.preventDefault();
                acceptSuggestion();
            }
        });
    }

    // Aplicar autocompletado a todos los inputs de tags existentes
    document.querySelectorAll('.tag-input-section input[type="text"]').forEach(setupTagAutocomplete);

    // Aplicar autocompletado a nuevos inputs cuando se creen
    const observer = new MutationObserver((mutations) => {
        mutations.forEach((mutation) => {
            mutation.addedNodes.forEach((node) => {
                if (node.nodeType === 1) { // Element node
                    const newInputs = node.querySelectorAll('.tag-input-section input[type="text"]');
                    newInputs.forEach(setupTagAutocomplete);
                }
            });
        });
    });

    observer.observe(channelListContainer, { childList: true, subtree: true });

    // --- Helper Functions ---

    // Función para obtener el color de un tag (usa el mapa global y el default)
    function getTagColor(tag) {
        return window.tagColors?.[tag] || window.DEFAULT_TAG_COLOR || '#cccccc';
    }

    // Función para escapar HTML (simple)
    function escapeHtml(unsafe) {
        if (!unsafe) return '';
        return unsafe
             .replace(/&/g, "&amp;")
             .replace(/</g, "&lt;")
             .replace(/>/g, "&gt;")
             .replace(/"/g, "&quot;")
             .replace(/'/g, "&#039;");
     }

    // Función para actualizar visualmente el color de todos los tags con un nombre específico
    function updateTagColorOnPage(tag, newColor) {
        // Actualizar span en la lista interactiva de la sidebar
         const sidebarTagSpan = interactiveTagList?.querySelector(`.tag-display[data-tag="${CSS.escape(tag)}"]`);
         if (sidebarTagSpan) sidebarTagSpan.style.backgroundColor = newColor;

         // Actualizar botón de filtro
         const filterButton = tagFilterList?.querySelector(`.tag-filter[data-tag="${CSS.escape(tag)}"]`);
         if (filterButton) {
              filterButton.style.backgroundColor = newColor;
              filterButton.style.borderColor = newColor; // También el borde si es relevante
         }

         // Actualizar spans en las tarjetas de canal (iterando)
         channelListContainer?.querySelectorAll(`.channel-card .tag-display`).forEach(span => {
             if (span.textContent === tag) { // Compara el texto dentro del span
                 span.style.backgroundColor = newColor;
             }
         });
    }

    // Actualiza la sección de tags de UN canal específico
    function updateChannelTagsDisplay(channelId, tags) {
        const tagsContainer = document.getElementById(`tags-${channelId}`);
        if (!tagsContainer) return;

        tagsContainer.innerHTML = ''; // Clear existing tags
        tags.forEach(tag => {
            const span = document.createElement('span');
            span.className = 'tag-display';
            span.textContent = tag;
            span.style.backgroundColor = getTagColor(tag); // Aplicar color
            tagsContainer.appendChild(span);
        });

        // Also update the input field to reflect the saved state (cleaned tags)
        const inputElement = document.getElementById(`input-${channelId}`);
        if(inputElement) {
             inputElement.value = tags.join(', ');
        }
    }

    // Actualiza la lista de botones de filtro y la lista interactiva de tags
    function updateTagFilters(uniqueTags) {
        // El catálogo de tags (allUniqueTagsList) vive en /tags: no debe impedir
        // que se actualicen los botones de filtro de esta página.
        if (!tagFilterList) return;

        // --- Update Filter Buttons ---
        const currentActiveButtons = Array.from(tagFilterList.querySelectorAll('.tag-filter.selected'))
            .map(button => button.dataset.tag);
        const currentExcludedButtons = Array.from(tagFilterList.querySelectorAll('.tag-filter.excluded'))
            .map(button => button.dataset.tag);

        tagFilterList.innerHTML = ''; // Clear existing filter buttons

        // Add "Show All" button
        const allButton = document.createElement('button');
        allButton.className = 'tag-filter';
        allButton.dataset.tag = 'all';
        allButton.textContent = 'Show All';
        allButton.style.backgroundColor = '#e0e0e0';
        allButton.style.borderColor = '#e0e0e0';
        if (currentActiveButtons.includes('all')) {
            allButton.classList.add('selected');
        }
        tagFilterList.appendChild(allButton);

        // Add "No Tags" button
        const noTagButton = document.createElement('button');
        noTagButton.className = 'tag-filter';
        noTagButton.dataset.tag = 'no-tag';
        noTagButton.textContent = 'No Tags';
        noTagButton.style.backgroundColor = '#ff6b6b';
        noTagButton.style.borderColor = '#ff6b6b';
        if (currentActiveButtons.includes('no-tag')) {
            noTagButton.classList.add('selected');
        } else if (currentExcludedButtons.includes('no-tag')) {
            noTagButton.classList.add('excluded');
        }
        tagFilterList.appendChild(noTagButton);

        // Add buttons for each unique tag
        uniqueTags.forEach(tag => {
            const button = document.createElement('button');
            const color = getTagColor(tag);
            button.className = 'tag-filter';
            button.dataset.tag = tag;
            button.textContent = tag;
            button.title = tag;
            button.style.backgroundColor = color;
            button.style.borderColor = color;
            if (currentActiveButtons.includes(tag)) {
                button.classList.add('selected');
            } else if (currentExcludedButtons.includes(tag)) {
                button.classList.add('excluded');
            }
            tagFilterList.appendChild(button);
        });

        updateTagFilterChrome();

         // --- Update "All Unique Tags" Interactive Display List ---
         // El editor de tags vive en /tags; en esta página puede no estar presente.
         if (!allUniqueTagsList) return;
         allUniqueTagsList.innerHTML = ''; // Clear existing tags
         uniqueTags.forEach(tag => {
            const color = getTagColor(tag);
            const tagEntryDiv = document.createElement('div');
            tagEntryDiv.className = 'tag-entry';

            const tagSpan = document.createElement('span');
            tagSpan.className = 'tag-display tag-clickable';
            tagSpan.dataset.tag = tag;
            tagSpan.style.backgroundColor = color;
            tagSpan.textContent = tag;

            const paletteDiv = document.createElement('div');
            paletteDiv.className = 'color-palette hidden';
            paletteDiv.innerHTML = `
                <button class="color-option" data-color="#ffadad" style="background-color:#ffadad;" title="#ffadad"></button>
                <button class="color-option" data-color="#ffd6a5" style="background-color:#ffd6a5;" title="#ffd6a5"></button>
                <button class="color-option" data-color="#fdffb6" style="background-color:#fdffb6;" title="#fdffb6"></button>
                <button class="color-option" data-color="#caffbf" style="background-color:#caffbf;" title="#caffbf"></button>
                <button class="color-option" data-color="#9bf6ff" style="background-color:#9bf6ff;" title="#9bf6ff"></button>
                <button class="color-option" data-color="#a0c4ff" style="background-color:#a0c4ff;" title="#a0c4ff"></button>
                <button class="color-option" data-color="#bdb2ff" style="background-color:#bdb2ff;" title="#bdb2ff"></button>
                <button class="color-option" data-color="#ffc6ff" style="background-color:#ffc6ff;" title="#ffc6ff"></button>
                <button class="color-option" data-color="${window.DEFAULT_TAG_COLOR || '#cccccc'}" style="background-color:${window.DEFAULT_TAG_COLOR || '#cccccc'};" title="Default Color">Reset</button>
            `;

            tagEntryDiv.appendChild(tagSpan);
            tagEntryDiv.appendChild(paletteDiv);
            allUniqueTagsList.appendChild(tagEntryDiv);
         });
    }

    // --- Panel "Canales nuevos" (se llena después de un Refresh) ---

    function renderNewChannelsPanel(channels) {
        if (!newChannelsPanel || !newChannelsItems) return;

        const newChannels = (channels || [])
            .filter(channel => newChannelIds.has(channel.channel_id))
            .sort((a, b) => (a.title || '').localeCompare(b.title || '', undefined, { sensitivity: 'base' }));

        newChannelsItems.innerHTML = '';
        newChannels.forEach(channel => {
            const item = document.createElement('li');
            const link = document.createElement('button');
            link.type = 'button';
            link.className = 'new-channel-chip';
            link.dataset.channelId = channel.channel_id;
            link.title = `Ir a ${channel.title}`;

            const thumbnailUrl = channel.thumbnail_url || '/static/placeholder.png';
            link.innerHTML = `
                <img src="${escapeHtml(thumbnailUrl)}" alt="" class="new-channel-chip-thumb">
                <span class="new-channel-chip-title">${escapeHtml(channel.title)}</span>
                <span class="new-channel-chip-done" title="Ya tiene tags o estrellas" aria-label="Ya tiene tags o estrellas">&#10003;</span>
            `;
            item.appendChild(link);
            newChannelsItems.appendChild(item);
        });

        if (newChannelsCount) newChannelsCount.textContent = newChannels.length;
        if (newChannelsEmpty) newChannelsEmpty.hidden = newChannels.length > 0;
        newChannelsItems.hidden = newChannels.length === 0;
        if (newChannelsFilterButton) newChannelsFilterButton.hidden = newChannels.length === 0;
        newChannelsPanel.hidden = false;
        updateNewChannelsProgress();
        syncNewChannelsFilterButton();
    }

    // Marca con ✓ los canales nuevos que ya tienen tags o rating
    function updateNewChannelsProgress() {
        if (!newChannelsItems || newChannelsPanel?.hidden) return;
        newChannelsItems.querySelectorAll('.new-channel-chip').forEach(chip => {
            const card = channelListContainer?.querySelector(`.channel-card[data-channel-id="${CSS.escape(chip.dataset.channelId)}"]`);
            let hasTags = false;
            try {
                const tags = JSON.parse(card?.dataset.tags || '[]');
                hasTags = Array.isArray(tags) && tags.length > 0;
            } catch (e) { /* ignore */ }
            const hasRating = parseInt(card?.dataset.rating || '0', 10) > 0;
            chip.classList.toggle('done', hasTags || hasRating);
        });
    }

    function syncNewChannelsFilterButton() {
        if (!newChannelsFilterButton) return;
        newChannelsFilterButton.classList.toggle('active', isNewFilterActive);
        newChannelsFilterButton.textContent = isNewFilterActive ? 'Ver todos' : 'Ver solo nuevos';
    }

    // Quita filtros de tag, rating y búsqueda para que un card oculto vuelva a verse
    function resetAllFilters() {
        tagFilterList.querySelectorAll('.tag-filter').forEach(button => button.classList.remove('selected', 'excluded'));
        tagFilterList.querySelector('.tag-filter[data-tag="all"]')?.classList.add('selected');
        ratingFilterList?.querySelectorAll('.rating-filter').forEach(button => button.classList.remove('selected'));
        ratingFilterList?.querySelector('.rating-filter[data-rating="any"]')?.classList.add('selected');
        if (searchInput && searchInput.value) {
            searchInput.value = '';
            searchInput.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }

    function revealChannelCard(channelId) {
        const card = channelListContainer?.querySelector(`.channel-card[data-channel-id="${CSS.escape(channelId)}"]`);
        if (!card) return;
        if (card.classList.contains('hidden')) {
            resetAllFilters();
            filterChannelsByTag();
        }
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.classList.remove('flash-highlight');
        void card.offsetWidth; // reinicia la animación si se clickea dos veces
        card.classList.add('flash-highlight');
        setTimeout(() => card.classList.remove('flash-highlight'), 2000);
    }

    // Índice de búsqueda: leer el DOM de cada tarjeta en cada filtrada costaba ~25 ms
    // con ~870 canales, así que se calcula una vez y se actualiza al guardar tags.
    const cardIndex = new WeakMap();

    function readCardTags(card) {
        try {
            const tags = JSON.parse(card.dataset.tags || '[]');
            return Array.isArray(tags) ? tags : [];
        } catch (e) {
            console.error('Error parsing tags data from card:', card.dataset.tags, e);
            return [];
        }
    }

    function indexCard(card) {
        const tags = readCardTags(card);
        const title = card.querySelector('.channel-info h3 a')?.textContent?.toLowerCase() || '';
        const entry = {
            tags,
            searchText: `${title} ${tags.join(' ').toLowerCase()}`
        };
        cardIndex.set(card, entry);
        return entry;
    }

    function getCardEntry(card) {
        return cardIndex.get(card) || indexCard(card);
    }

    function indexAllCards() {
        channelListContainer?.querySelectorAll('.channel-card').forEach(indexCard);
    }

    function channelMatchesSearch(card, searchText) {
        if (!searchText) return true;
        return getCardEntry(card).searchText.includes(searchText);
    }

    function getIncludedTags() {
        return Array.from(tagFilterList?.querySelectorAll('.tag-filter.selected:not([data-tag="all"])') || [])
            .map(button => button.dataset.tag);
    }

    function getExcludedTags() {
        return Array.from(tagFilterList?.querySelectorAll('.tag-filter.excluded') || [])
            .map(button => button.dataset.tag);
    }

    // Apaga los tags no elegidos, muestra "Limpiar" y el interruptor Y/O
    function updateTagFilterChrome() {
        if (!tagFilterList) return;
        const included = getIncludedTags();
        const excluded = getExcludedTags();
        const active = included.length + excluded.length;

        tagFilterList.classList.toggle('filtering', active > 0);
        if (clearTagFiltersButton) clearTagFiltersButton.hidden = active === 0;
        if (tagFilterCount) tagFilterCount.textContent = String(active);

        if (tagMatchToggle) {
            // Solo importa elegir entre "y" y "o" cuando hay dos o más tags incluidos
            tagMatchToggle.hidden = included.length < 2;
            tagMatchToggle.querySelectorAll('.tag-match-option').forEach(button => {
                button.classList.toggle('active', button.dataset.mode === tagMatchMode);
            });
        }
    }

    function channelMatchesRating(card, selectedRatings) {
        // Sin filtro activo: pasa todo
        if (!selectedRatings || selectedRatings.length === 0 || selectedRatings.includes('any')) {
            return true;
        }
        const cardRating = parseInt(card.dataset.rating || '0', 10);
        return selectedRatings.includes(String(cardRating));
    }

    // Filtra los canales visibles basado en tags + rating + búsqueda + filtro NEW
    function filterChannelsByTag() {
        if (!channelListContainer) return;
        const cards = channelListContainer.querySelectorAll('.channel-card');
        let visibleCount = 0;
        const searchText = searchInput?.value?.toLowerCase().trim() || '';

        const includedTags = getIncludedTags();
        const excludedTags = getExcludedTags();

        // Obtener todos los ratings seleccionados
        const selectedRatings = Array.from(ratingFilterList?.querySelectorAll('.rating-filter.selected') || [])
            .map(button => button.dataset.rating);

        cards.forEach(card => {
            const tagsOnCard = getCardEntry(card).tags;
            const hasTag = (tag) => (tag === 'no-tag' ? tagsOnCard.length === 0 : tagsOnCard.includes(tag));

            let passesTags = true;
            if (includedTags.length) {
                passesTags = tagMatchMode === 'or' ? includedTags.some(hasTag) : includedTags.every(hasTag);
            }
            if (passesTags && excludedTags.length) {
                passesTags = !excludedTags.some(hasTag);
            }

            const isNewChannel = card.dataset.isNew === 'true';
            const passesNewFilter = !isNewFilterActive || isNewChannel;
            const passesSearch = channelMatchesSearch(card, searchText);
            const passesRating = channelMatchesRating(card, selectedRatings);

            if (passesTags && passesRating && passesNewFilter && passesSearch) {
                card.classList.remove('hidden');
                visibleCount++;
            } else {
                card.classList.add('hidden');
            }
        });

        if (channelCountSpan) {
             channelCountSpan.textContent = visibleCount;
        }
        updateNewChannelsProgress();
    }

    // Redibuja la lista COMPLETA de canales (usado después de refresh)
    function updateChannelList(channels) {
         if (!channelListContainer) return;
         channelListContainer.innerHTML = ''; // Clear existing channels

        if (!channels || channels.length === 0) {
             channelListContainer.innerHTML = '<p>No channels found.</p>';
             if (channelCountSpan) channelCountSpan.textContent = '0';
             return;
        }

         channels.forEach(channel => {
             const card = document.createElement('div');
             card.className = 'channel-card';
             card.dataset.channelId = channel.channel_id;
             card.dataset.tags = JSON.stringify(channel.tags || []); // Store tags as JSON string
             card.dataset.isNew = newChannelIds.has(channel.channel_id) ? 'true' : 'false';
             card.dataset.rating = String(Number.isInteger(channel.rating) ? channel.rating : 0);

             const tagsHtml = (channel.tags || [])
                 .map(tag => `<span class="tag-display" style="background-color: ${getTagColor(tag)};">${escapeHtml(tag)}</span>`)
                 .join('');
             const tagsValue = (channel.tags || []).join(', ');
             const currentRating = Number.isInteger(channel.rating) ? channel.rating : 0;
             const starsHtml = Array.from({ length: 5 }, (_, index) => {
                 const value = index + 1;
                 const filled = value <= currentRating ? 'filled' : '';
                 return `<span class="star ${filled}" data-value="${value}">&#9733;</span>`;
             }).join('');
             const clearRatingHtml = currentRating > 0
                ? '<span class="clear-rating" title="Clear rating">&#10006;</span>'
                : '';

             // Usar placeholder si no hay thumbnail
             const thumbnailUrl = channel.thumbnail_url || '/static/placeholder.png';

             card.innerHTML = `
                <img src="${thumbnailUrl}" alt="${escapeHtml(channel.title)} thumbnail" class="thumbnail" loading="lazy" decoding="async">
                <div class="channel-info">
                    <h3>
                        <a href="https://www.youtube.com/channel/${channel.channel_id}" target="_blank" rel="noopener noreferrer" title="Visit channel on YouTube">
                            ${escapeHtml(channel.title)}
                        </a>
                    </h3>
                    <div class="rating-stars" data-channel-id="${channel.channel_id}">
                        ${starsHtml}
                        ${clearRatingHtml}
                    </div>
                    <div class="current-tags" id="tags-${channel.channel_id}">${tagsHtml}</div>
                    <div class="tag-input-section">
                        <input type="text" id="input-${channel.channel_id}" placeholder="Add tags (comma-separated)" value="${escapeHtml(tagsValue)}">
                        <button class="save-tags-button" data-channel-id="${channel.channel_id}">Save Tags</button>
                        <span class="status-message" id="status-${channel.channel_id}"></span>
                    </div>
                </div>
             `;
             channelListContainer.appendChild(card);
         });

        indexAllCards();

        if (channelCountSpan) {
            channelCountSpan.textContent = channels.length;
        }
    }


    // --- Event Listeners ---

    // Event delegation for saving tags
    if (channelListContainer) {
        channelListContainer.addEventListener('click', async (event) => {
            if (event.target.classList.contains('save-tags-button')) {
                const button = event.target;
                const channelId = button.dataset.channelId;
                const inputElement = document.getElementById(`input-${channelId}`);
                const tagsString = inputElement.value.trim();
                const statusElement = document.getElementById(`status-${channelId}`);

                button.disabled = true;
                statusElement.textContent = 'Saving...';
                statusElement.className = 'status-message';

                try {
                    const response = await fetch(`/api/tags/${channelId}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ tags: tagsString }),
                    });
                    const result = await response.json();

                    if (response.ok && result.success) {
                        window.tagColors = result.tag_colors;
                        updateChannelTagsDisplay(channelId, result.tags);
                        const card = button.closest('.channel-card');
                        if (card) {
                            card.dataset.tags = JSON.stringify(result.tags);
                            indexCard(card);
                        }
                        
                        updateTagFilters(result.unique_tags);
                        
                        // Re-apply current filter
                        filterChannelsByTag();
                        
                        statusElement.textContent = 'Saved!';
                        statusElement.classList.add('success');
                    } else {
                        throw new Error(result.message || 'Failed to save tags.');
                    }
                } catch (error) {
                    console.error('Error saving tags:', error);
                    statusElement.textContent = `Error: ${error.message}`;
                    statusElement.classList.add('error');
                } finally {
                    button.disabled = false;
                    setTimeout(() => {
                         if (statusElement.textContent === 'Saved!' || statusElement.textContent.startsWith('Error:')) {
                              statusElement.textContent = '';
                              statusElement.className = 'status-message';
                         }
                    }, 3000);
                }
            }
        });

        // Allow pressing Enter in tag input to save
        channelListContainer.addEventListener('keypress', (event) => {
             if (event.key === 'Enter' && event.target.tagName === 'INPUT' && event.target.id.startsWith('input-')) {
                 event.preventDefault();
                 const channelId = event.target.id.split('-')[1];
                 const saveButton = channelListContainer.querySelector(`.save-tags-button[data-channel-id="${channelId}"]`);
                 if (saveButton) saveButton.click();
             }
        });

        // --- NEW: Event delegation for rating stars ---
        channelListContainer.addEventListener('click', async (event) => {
            const star = event.target.closest('.star');
            const clearButton = event.target.closest('.clear-rating');
            const ratingContainer = event.target.closest('.rating-stars');

            if (!ratingContainer || (!star && !clearButton)) {
                 return; // Click wasn't on a star or the clear button inside a rating container
            }

            const channelId = ratingContainer.dataset.channelId;
            let newRating = null;

            if (star) {
                 newRating = parseInt(star.dataset.value, 10);
            } else if (clearButton) {
                 newRating = null; // Signal to clear the rating
            }

            // Prevent sending update if rating didn't change (e.g., clicking current rating)
            // This check might be optional depending on desired UX
            // const currentRating = Array.from(ratingContainer.querySelectorAll('.star.filled')).length;
            // if (newRating === currentRating) return;

            // Visually provide immediate feedback (optional, could wait for server response)
            // updateStarsVisual(ratingContainer, newRating);

            try {
                const response = await fetch(`/api/rating/${channelId}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ rating: newRating }), // Send null to clear
                });
                const result = await response.json();

                if (response.ok && result.success) {
                    console.log(`Rating updated for ${channelId} to ${result.rating}`);
                    // Update stars definitively based on server response
                    updateStarsVisual(ratingContainer, result.rating);

                    // Sincronizar data-rating del card y refiltrar por si el filtro de rating está activo
                    const card = ratingContainer.closest('.channel-card');
                    if (card) card.dataset.rating = String(result.rating ?? 0);
                    filterChannelsByTag();

                    // OPTIONAL: Re-render the entire channel list to reflect the new order
                    // This is simpler than trying to reorder elements in the DOM
                    // updateChannelList(result.channels);
                    // updateTagFilters(result.unique_tags); // Might need tags if re-rendering
                    // Be aware this might lose scroll position etc.

                    // Simpler: Just update the visual stars, order updates on next full page load/refresh

                } else {
                    throw new Error(result.message || 'Failed to update rating.');
                    // Revert visual change if immediate feedback was given
                    // updateStarsVisual(ratingContainer, currentRating); // Revert to original
                }
            } catch (error) {
                console.error('Error updating rating:', error);
                alert(`Error updating rating: ${error.message}`);
                // Revert visual change if immediate feedback was given
                // updateStarsVisual(ratingContainer, currentRating); // Revert to original
            }
        });
        // --- END NEW: Event delegation for rating stars ---

    // Event listener for tag filtering
    if (tagFilterList) {
        tagFilterList.addEventListener('click', (event) => {
            if (event.target.classList.contains('tag-filter')) {
                    const clickedTag = event.target.dataset.tag;
                    
                    // Si se hace clic en "all", deseleccionar todo lo demás
                    if (clickedTag === 'all') {
                        tagFilterList.querySelectorAll('.tag-filter').forEach(button => {
                            button.classList.remove('selected', 'excluded');
                        });
                        event.target.classList.add('selected');
                    } else {
                        // Cada click avanza un estado: incluir → excluir → sin filtro
                        cycleTagState(event.target);
                    }

                    updateTagFilterChrome();
                    filterChannelsByTag();
            }
        });
    }

    if (ratingFilterList) {
        ratingFilterList.addEventListener('click', (event) => {
            const button = event.target.closest('.rating-filter');
            if (!button) return;
            const rating = button.dataset.rating;
            const anyButton = ratingFilterList.querySelector('.rating-filter[data-rating="any"]');

            if (rating === 'any') {
                ratingFilterList.querySelectorAll('.rating-filter.selected').forEach(b => b.classList.remove('selected'));
                button.classList.add('selected');
            } else {
                if (anyButton) anyButton.classList.remove('selected');
                button.classList.toggle('selected');
                // Si no queda ninguno, volver a "Todas"
                if (!ratingFilterList.querySelector('.rating-filter.selected') && anyButton) {
                    anyButton.classList.add('selected');
                }
            }
            filterChannelsByTag();
        });
    }

    // Event listener for refresh button
    if (refreshButton) {
        refreshButton.addEventListener('click', async () => {
            refreshStatus.textContent = 'Refreshing... please wait.';
            refreshStatus.className = '';
            refreshButton.disabled = true;

            try {
                const response = await fetch('/refresh_from_youtube', { method: 'POST' });
                const result = await response.json();

                if (response.ok && result.success) {
                    refreshStatus.textContent = result.message || 'Refresh successful!';
                    refreshStatus.classList.add('success');
                    // Actualizar datos globales y redibujar todo
                    window.tagColors = result.tag_colors;
                    newChannelIds = new Set(result.new_channel_ids || []);
                    isNewFilterActive = false;
                    updateChannelList(result.channels);
                    updateTagFilters(result.unique_tags);
                    // Reset filters (tag, rating, búsqueda) para que los canales nuevos queden visibles
                    resetAllFilters();
                    filterChannelsByTag();
                    renderNewChannelsPanel(result.channels);
                } else {
                    const error = new Error(result.message || 'Failed to refresh from YouTube.');
                    error.reason = result.error_reason;
                    throw error;
                }

            } catch (error) {
                console.error('Error refreshing subscriptions:', error);
                refreshStatus.textContent = `Error: ${error.message}`;
                refreshStatus.classList.add(error.reason === 'quotaExceeded' ? 'quota-warning' : 'error');
            } finally {
                refreshButton.disabled = false;
                setTimeout(() => {
                    refreshStatus.textContent = '';
                    refreshStatus.className = '';
                }, 5000);
            }
        });
    }

    if (newChannelsItems) {
        newChannelsItems.addEventListener('click', (event) => {
            const chip = event.target.closest('.new-channel-chip');
            if (chip) revealChannelCard(chip.dataset.channelId);
        });
    }

    if (newChannelsFilterButton) {
        newChannelsFilterButton.addEventListener('click', () => {
            if (newChannelIds.size === 0) return;
            isNewFilterActive = !isNewFilterActive;
            if (isNewFilterActive) resetAllFilters();
            syncNewChannelsFilterButton();
            filterChannelsByTag();
        });
    }

    if (newChannelsCloseButton) {
        newChannelsCloseButton.addEventListener('click', () => {
            newChannelsPanel.hidden = true;
            if (isNewFilterActive) {
                isNewFilterActive = false;
                syncNewChannelsFilterButton();
                filterChannelsByTag();
            }
        });
    }

    // Event listeners for Interactive Tag List (Color Palette)
    if (interactiveTagList) {
        // Listener para MOSTRAR/OCULTAR paleta
        interactiveTagList.addEventListener('click', (event) => {
            if (event.target.classList.contains('tag-clickable')) {
                const palette = event.target.nextElementSibling;
                if (palette && palette.classList.contains('color-palette')) {
                    interactiveTagList.querySelectorAll('.color-palette:not(.hidden)')
                        .forEach(p => { if (p !== palette) p.classList.add('hidden'); });
                    palette.classList.toggle('hidden');
                }
                 // Ocultar la paleta si se hace clic fuera de ella o del tag
                 document.addEventListener('click', hidePaletteOnClickOutside, { once: true, capture: true });
            }
        }, true); // Use capture phase maybe? Or handle outside click better. Let's try basic first.

        // Listener para SELECCIONAR color
        interactiveTagList.addEventListener('click', async (event) => {
            if (event.target.classList.contains('color-option')) {
                event.stopPropagation(); // Prevent click from bubbling up to the toggle listener immediately
                const button = event.target;
                const newColor = button.dataset.color;
                const tagEntry = button.closest('.tag-entry');
                const tagSpan = tagEntry?.querySelector('.tag-display');
                const tag = tagSpan?.dataset.tag;
                const palette = button.closest('.color-palette');

                if (!tag || !newColor || !palette) return;

                palette.classList.add('hidden'); // Ocultar paleta

                if (getTagColor(tag) === newColor) return; // No hacer nada si el color es el mismo

                try {
                    const response = await fetch(`/api/tags/color/${encodeURIComponent(tag)}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ color: newColor }),
                    });
                    const result = await response.json();

                    if (response.ok && result.success) {
                        window.tagColors = result.all_colors; // Actualizar mapa global
                        updateTagColorOnPage(tag, newColor); // Actualizar UI
                    } else {
                        throw new Error(result.message || 'Failed to update color');
                    }
                } catch (error) {
                    console.error(`Error updating color for tag ${tag}:`, error);
                    alert(`Error updating color: ${error.message}`); // Informar al usuario
                }
            }
        });
    }

     // Helper to hide palettes when clicking outside
     function hidePaletteOnClickOutside(event) {
        if (!interactiveTagList) return;
         const openPalette = interactiveTagList.querySelector('.color-palette:not(.hidden)');
         if (openPalette && !openPalette.contains(event.target) && !openPalette.previousElementSibling.contains(event.target)) {
             openPalette.classList.add('hidden');
         } else if (openPalette) {
             // Re-attach listener if click was inside but didn't close it (e.g. on palette bg)
             document.addEventListener('click', hidePaletteOnClickOutside, { once: true, capture: true });
         }
     }
    }

    // Estados de un chip de tag: incluir (✓) → excluir (✕) → sin filtro
    function cycleTagState(button, backwards) {
        tagFilterList.querySelector('.tag-filter[data-tag="all"]')?.classList.remove('selected');

        if (button.classList.contains('selected')) {
            button.classList.remove('selected');
            if (!backwards) button.classList.add('excluded');
        } else if (button.classList.contains('excluded')) {
            button.classList.remove('excluded');
            if (backwards) button.classList.add('selected');
        } else {
            button.classList.add(backwards ? 'excluded' : 'selected');
        }

        if (!tagFilterList.querySelector('.tag-filter.selected, .tag-filter.excluded')) {
            tagFilterList.querySelector('.tag-filter[data-tag="all"]')?.classList.add('selected');
        }

        updateTagFilterChrome();
        filterChannelsByTag();
    }

    // Click derecho: ir directo a excluir, sin pasar por incluir
    if (tagFilterList) {
        tagFilterList.addEventListener('contextmenu', (event) => {
            const button = event.target.closest('.tag-filter');
            if (!button || button.dataset.tag === 'all') return;
            event.preventDefault();
            cycleTagState(button, true);
        });
    }

    if (tagMatchToggle) {
        tagMatchToggle.addEventListener('click', (event) => {
            const button = event.target.closest('.tag-match-option');
            if (!button) return;
            tagMatchMode = button.dataset.mode === 'or' ? 'or' : 'and';
            try { localStorage.setItem('tag-match-mode', tagMatchMode); } catch (e) { /* ignorar */ }
            updateTagFilterChrome();
            filterChannelsByTag();
        });
    }

    if (clearTagFiltersButton) {
        clearTagFiltersButton.addEventListener('click', () => {
            tagFilterList.querySelectorAll('.tag-filter').forEach(button => button.classList.remove('selected', 'excluded'));
            tagFilterList.querySelector('.tag-filter[data-tag="all"]')?.classList.add('selected');
            updateTagFilterChrome();
            filterChannelsByTag();
        });
    }

    // Initial filter application (show all)
    indexAllCards();
    updateTagFilterChrome();
    filterChannelsByTag();

    if (searchInput) {
        // Sin espera, cada tecla filtraba las ~870 tarjetas y se sentía trabado
        let searchTimer = null;
        searchInput.addEventListener('input', () => {
            clearTimeout(searchTimer);
            searchTimer = setTimeout(filterChannelsByTag, 120);
        });
    }

    // Botón X para limpiar cualquier input dentro de un wrapper .input-with-clear
    document.querySelectorAll('.input-with-clear').forEach(wrapper => {
        const input = wrapper.querySelector('input');
        const clearBtn = wrapper.querySelector('.input-clear-button');
        if (!input || !clearBtn) return;
        const sync = () => { clearBtn.hidden = !input.value; };
        sync();
        input.addEventListener('input', sync);
        clearBtn.addEventListener('click', () => {
            input.value = '';
            sync();
            input.focus();
            input.dispatchEvent(new Event('input', { bubbles: true }));
        });
    });

}); // End of DOMContentLoaded

// --- NEW Helper function to update star visuals ---
function updateStarsVisual(ratingContainer, ratingValue) {
     if (!ratingContainer) return;
     const stars = ratingContainer.querySelectorAll('.star');
     const numericRating = ratingValue === null ? 0 : parseInt(ratingValue, 10);
     stars.forEach((star, index) => {
         if (index < numericRating) {
             star.classList.add('filled');
         } else {
             star.classList.remove('filled');
         }
     });

     // Add or remove the clear button based on the rating
     let clearButton = ratingContainer.querySelector('.clear-rating');
     if (numericRating > 0 && !clearButton) {
         clearButton = document.createElement('span');
         clearButton.className = 'clear-rating';
         clearButton.title = 'Clear rating';
         clearButton.innerHTML = '&#10006;'; // Simple X
         ratingContainer.appendChild(clearButton);
     } else if (numericRating === 0 && clearButton) {
         clearButton.remove();
     }
}
// --- END NEW Helper function ---
