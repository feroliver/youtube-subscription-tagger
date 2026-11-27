// Página de tags: color, renombrar/fusionar y borrar, desde una ventana de diálogo.
document.addEventListener('DOMContentLoaded', () => {
    const list = document.getElementById('tag-list');
    const dialog = document.getElementById('tag-dialog');
    if (!list || !dialog) return;

    const chip = document.getElementById('tag-dialog-chip');
    const countText = document.getElementById('tag-dialog-count');
    const palette = document.getElementById('tag-dialog-palette');
    const renameForm = document.getElementById('tag-rename-form');
    const renameInput = document.getElementById('tag-rename-input');
    const deleteButton = document.getElementById('tag-delete-button');
    const errorBox = document.getElementById('tag-dialog-error');

    let current = null;  // { tag, count, card }
    let confirmingDelete = false;

    function tagColor(tag) {
        return (window.tagColors && window.tagColors[tag]) || window.DEFAULT_TAG_COLOR || '#cccccc';
    }

    function showError(message) {
        errorBox.textContent = message;
        errorBox.hidden = !message;
    }

    async function postJson(url, body) {
        const response = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        let result = {};
        try { result = await response.json(); } catch (e) { /* sin JSON */ }
        if (!response.ok || !result.success) throw new Error(result.message || `Error ${response.status}`);
        return result;
    }

    function goWithMessage(message) {
        location.href = `${location.pathname}?mensaje=${encodeURIComponent(message)}`;
    }

    function resetDeleteButton() {
        confirmingDelete = false;
        deleteButton.textContent = current
            ? `Borrar este tag de ${current.count} canal${current.count === 1 ? '' : 'es'}`
            : 'Borrar este tag';
    }

    function openDialog(card) {
        current = { tag: card.dataset.tag, count: Number(card.dataset.count), card };
        chip.textContent = current.tag;
        chip.style.backgroundColor = tagColor(current.tag);
        countText.textContent = `Lo usan ${current.count} canal${current.count === 1 ? '' : 'es'}.`;
        renameInput.value = current.tag;
        palette.querySelectorAll('.color-option').forEach(button => {
            button.classList.toggle('selected', button.dataset.color === tagColor(current.tag));
        });
        showError('');
        resetDeleteButton();
        dialog.showModal();
        renameInput.select();
    }

    list.addEventListener('click', (event) => {
        const card = event.target.closest('.tag-card');
        if (card) openDialog(card);
    });

    // Click fuera del contenido del diálogo: cerrar
    dialog.addEventListener('click', (event) => {
        if (event.target === dialog) dialog.close();
    });

    palette.addEventListener('click', async (event) => {
        const button = event.target.closest('.color-option');
        if (!button || !current) return;
        const color = button.dataset.color;
        try {
            const result = await postJson(`/api/tags/color/${encodeURIComponent(current.tag)}`, { color });
            window.tagColors = result.all_colors;
            chip.style.backgroundColor = color;
            current.card.querySelector('.tag-display').style.backgroundColor = color;
            palette.querySelectorAll('.color-option').forEach(b => b.classList.toggle('selected', b === button));
            showError('');
        } catch (error) {
            showError(`No se pudo cambiar el color: ${error.message}`);
        }
    });

    renameForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (!current) return;
        const newName = renameInput.value.trim();
        if (!newName || newName === current.tag) {
            dialog.close();
            return;
        }
        try {
            const result = await postJson('/api/tags/renombrar', { old: current.tag, new: newName });
            goWithMessage(result.merged
                ? `«${current.tag}» se fusionó con «${newName}» (${result.changed} canales).`
                : `«${current.tag}» ahora se llama «${newName}» (${result.changed} canales).`);
        } catch (error) {
            showError(`No se pudo renombrar: ${error.message}`);
        }
    });

    // Borrar pide confirmación con un segundo click en el mismo botón
    deleteButton.addEventListener('click', async () => {
        if (!current) return;
        if (!confirmingDelete) {
            confirmingDelete = true;
            deleteButton.textContent = `¿Seguro? Click de nuevo para quitar «${current.tag}» de ${current.count} canal${current.count === 1 ? '' : 'es'}`;
            return;
        }
        try {
            const result = await postJson('/api/tags/borrar', { tag: current.tag });
            goWithMessage(`Se borró «${current.tag}» de ${result.changed} canales.`);
        } catch (error) {
            showError(`No se pudo borrar: ${error.message}`);
            resetDeleteButton();
        }
    });

    dialog.addEventListener('close', () => {
        current = null;
        resetDeleteButton();
    });
});
