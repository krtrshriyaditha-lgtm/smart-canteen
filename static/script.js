function selectItem(name, prepTime) {
    document.getElementById('item_name').value = name;
    document.getElementById('prep_time').value = prepTime;
}

// Auto-refresh Student Menu based on selected pickup time slot
async function loadStudentMenu() {
    const menuGrid = document.getElementById('student-menu-grid');
    const slotSelect = document.getElementById('time_slot');
    if (!menuGrid || !slotSelect) return;

    const currentSlot = slotSelect.value;
    const res = await fetch(`/api/menu?slot=${encodeURIComponent(currentSlot)}`);
    const items = await res.json();

    if (items.length === 0) {
        menuGrid.innerHTML = `<p>No dishes are currently available in the canteen.</p>`;
        return;
    }

    // Clear selected item if it became unavailable for the chosen slot
    const currentSelected = document.getElementById('item_name').value;
    if (currentSelected) {
        const matched = items.find(item => item.name === currentSelected);
        if (!matched || !matched.available_for_slot) {
            document.getElementById('item_name').value = '';
            document.getElementById('prep_time').value = '';
        }
    }

    menuGrid.innerHTML = items.map(item => {
        if (!item.available_for_slot) {
            return `
                <div class="card unavailable-card">
                    <h3>${item.name}</h3>
                    <p class="price">₹${item.price}</p>
                    <p class="prep">Unavailable in this slot</p>
                    <button type="button" disabled>Unavailable</button>
                </div>
            `;
        }
        return `
            <div class="card">
                <h3>${item.name}</h3>
                <p class="price">₹${item.price}</p>
                <p class="prep">Prep Time: ${item.prep_time} mins</p>
                <button type="button" onclick="selectItem('${item.name.replace(/'/g, "\\'")}', ${item.prep_time})">
                    Select Item
                </button>
            </div>
        `;
    }).join('');
}

async function updateSlotLoad() {
    const slotSelect = document.getElementById('time_slot');
    const liveWait = document.getElementById('live-wait');
    if (!slotSelect || !liveWait) return;

    const res = await fetch(`/api/slot-wait?slot=${encodeURIComponent(slotSelect.value)}`);
    const data = await res.json();
    liveWait.textContent = `${data.slot_wait} mins`;
}

function onStudentSlotChange() {
    updateSlotLoad();
    loadStudentMenu();
}

async function loadStudentOrders() {
    const ordersBody = document.getElementById('student-orders-body');
    if (!ordersBody) return;

    const res = await fetch('/api/student-orders');
    const orders = await res.json();

    const openBtn = document.getElementById('open-orders-btn');
    if (openBtn) {
        openBtn.textContent = orders.length > 0
            ? `Live Order Status (${orders.length})`
            : 'Live Order Status';
    }

    if (orders.length === 0) {
        ordersBody.innerHTML = `<tr><td colspan="7">No active orders on the board.</td></tr>`;
        return;
    }

    ordersBody.innerHTML = orders.map(order => {
        const isReady = order.status === 'Ready';
        const pillClass = isReady ? 'status-ready' : 'status-preparing';
        const statusText = isReady ? 'Ready for Pickup' : 'Preparing...';
        return `
            <tr>
                <td><strong>#${order.order_id}</strong></td>
                <td>${order.student_name}</td>
                <td>${order.item_name} (x${order.quantity})</td>
                <td><span class="slot-tag">${order.time_slot}</span></td>
                <td>${isReady ? '0 mins' : order.estimated_wait + ' mins'}</td>
                <td><span class="status-pill ${pillClass}">${statusText}</span></td>
                <td>
                    <button class="pickup-btn" onclick="markPickedUp(${order.order_id})" ${isReady ? '' : 'disabled'}>Picked Up</button>
                </td>
            </tr>
        `;
    }).join('');
}

async function markPickedUp(orderId) {
    const res = await fetch(`/api/pickup/${orderId}`, { method: 'POST' });
    if (res.status === 401) {
        window.location.href = '/student/login';
        return;
    }
    if (!res.ok) {
        const err = await res.json();
        alert(err.error || 'Order is not ready for pickup yet.');
    }
    loadStudentOrders();
}

const orderForm = document.getElementById('order-form');
if (orderForm) {
    onStudentSlotChange();
    loadStudentOrders();
    setInterval(loadStudentMenu, 5000);
    setInterval(updateSlotLoad, 5000);
    setInterval(loadStudentOrders, 5000);

    orderForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const payload = {
            student_name: document.getElementById('student_name').value,
            item_name: document.getElementById('item_name').value,
            time_slot: document.getElementById('time_slot').value,
            prep_time: document.getElementById('prep_time').value,
            quantity: document.getElementById('quantity').value
        };

        if (!payload.item_name) {
            alert("Please click 'Select Item' on an available food card first!");
            return;
        }

        const res = await fetch('/api/order', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        if (res.status === 401) {
            window.location.href = '/student/login';
            return;
        }
        const data = await res.json();

        if (res.ok) {
            const box = document.getElementById('order-confirmation');
            box.classList.remove('hidden');
            box.innerHTML = `
                <strong>Order Confirmed!</strong><br>
                Token Number: <strong>#${data.order_id}</strong><br>
                Pickup Slot: <strong>${data.time_slot}</strong><br>
                Predicted Wait Inside Slot: <strong>${data.estimated_wait} minutes</strong>
            `;
            document.getElementById('live-wait').textContent = `${data.new_slot_wait} mins`;
            document.getElementById('student_name').value = '';
            document.getElementById('item_name').value = '';
            document.getElementById('quantity').value = 1;
            loadStudentOrders();
        } else {
            alert(data.error);
        }
    });
}

// --- Kitchen Dashboard Functions ---
async function loadKitchenQueue() {
    const queueContainer = document.getElementById('queue-by-slot');
    if (!queueContainer) return;

    const res = await fetch('/api/queue');
    if (res.status === 401) {
        window.location.href = '/login';
        return;
    }
    const data = await res.json();

    document.getElementById('kitchen-total-wait').textContent = `${data.total_wait} mins`;

    const slotFilter = document.getElementById('queue_slot_filter')?.value || 'ALL';
    const groups = (data.grouped_orders || []).filter(
        g => slotFilter === 'ALL' || g.time_slot === slotFilter
    );

    if (groups.length === 0) {
        queueContainer.innerHTML = `<div class="order-box" style="margin-top: 0;">No pending orders${slotFilter === 'ALL' ? ' in queue' : ` for ${slotFilter}`}.</div>`;
        return;
    }

    queueContainer.innerHTML = groups.map(group => `
        <div class="slot-queue-group">
            <div class="slot-queue-header">
                <span class="slot-tag">${group.time_slot}</span>
                <span><strong>${group.orders.length}</strong> order(s) • Slot Workload: <strong>${group.slot_wait} mins</strong></span>
            </div>
            <div class="table-responsive">
                <table>
                    <thead>
                        <tr>
                            <th>Token #</th>
                            <th>Student</th>
                            <th>Item (Qty)</th>
                            <th>Prep Time</th>
                            <th>Action</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${group.orders.map(order => `
                            <tr>
                                <td><strong>#${order.order_id}</strong></td>
                                <td>${order.student_name}</td>
                                <td>${order.item_name} (x${order.quantity})</td>
                                <td>${order.total_prep_time} mins</td>
                                <td>
                                    <button class="ready-btn" onclick="markReady(${order.order_id})">Mark Ready</button>
                                </td>
                            </tr>
                        `).join('')}
                    </tbody>
                </table>
            </div>
        </div>
    `).join('');
}

async function markReady(orderId) {
    await fetch(`/api/complete/${orderId}`, { method: 'POST' });
    loadKitchenQueue();
}

async function loadKitchenMenu() {
    const menuBody = document.getElementById('kitchen-menu-body');
    const slotSelect = document.getElementById('kitchen_slot_select');
    if (!menuBody || !slotSelect) return;

    const selectedSlot = slotSelect.value;
    const res = await fetch(`/api/menu?slot=${encodeURIComponent(selectedSlot)}`);
    const items = await res.json();

    if (items.length === 0) {
        menuBody.innerHTML = `<tr><td colspan="5">Menu is currently empty. Add a dish above.</td></tr>`;
        return;
    }

    menuBody.innerHTML = items.map(item => {
        const isAvail = item.available_for_slot;
        const statusBadge = isAvail
            ? `<span class="status-pill status-ready">Available</span>`
            : `<span class="status-pill status-preparing">Unavailable in Slot</span>`;
        const toggleBtn = isAvail
            ? `<button class="warn-btn" onclick="toggleSlotAvailability(${item.item_id}, false)">Unavailable for Slot</button>`
            : `<button class="enable-btn" onclick="toggleSlotAvailability(${item.item_id}, true)">Make Available</button>`;

        return `
            <tr>
                <td><strong>${item.name}</strong></td>
                <td>₹${item.price}</td>
                <td>${item.prep_time} mins</td>
                <td>${statusBadge}</td>
                <td>
                    ${toggleBtn}
                    <button class="delete-btn" onclick="deleteDish(${item.item_id})">Delete Dish</button>
                </td>
            </tr>
        `;
    }).join('');
}

async function toggleSlotAvailability(itemId, makeAvailable) {
    const selectedSlot = document.getElementById('kitchen_slot_select').value;
    await fetch('/api/slot-availability', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            item_id: itemId,
            time_slot: selectedSlot,
            available: makeAvailable
        })
    });
    loadKitchenMenu();
}

const addDishForm = document.getElementById('add-dish-form');
if (addDishForm) {
    addDishForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const payload = {
            name: document.getElementById('new_dish_name').value,
            price: document.getElementById('new_dish_price').value,
            prep_time: document.getElementById('new_dish_prep').value
        };

        const res = await fetch('/api/menu', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        if (res.ok) {
            addDishForm.reset();
            loadKitchenMenu();
        } else {
            const err = await res.json();
            alert(err.error);
        }
    });
}

async function deleteDish(itemId) {
    await fetch(`/api/menu/${itemId}`, { method: 'DELETE' });
    loadKitchenMenu();
}

if (document.getElementById('queue-by-slot')) {
loadKitchenQueue();
loadKitchenMenu();
setInterval(loadKitchenQueue, 5000);
}

function openOrdersModal() {
    const modal = document.getElementById('orders-modal');
    if (modal) {
        modal.classList.remove('hidden');
        loadStudentOrders();
    }
}

function closeOrdersModal() {
    const modal = document.getElementById('orders-modal');
    if (modal) {
        modal.classList.add('hidden');
    }
}

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeOrdersModal();
});

// Student Portal PWA registration & install prompt
if ('serviceWorker' in navigator && document.getElementById('order-form')) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
}

let deferredInstallPrompt = null;
const installAppBtn = document.getElementById('install-app-btn');
window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    if (installAppBtn) {
        installAppBtn.classList.remove('hidden');
    }
});

if (installAppBtn) {
    installAppBtn.addEventListener('click', async () => {
        if (!deferredInstallPrompt) return;
        deferredInstallPrompt.prompt();
        await deferredInstallPrompt.userChoice;
        deferredInstallPrompt = null;
        installAppBtn.classList.add('hidden');
    });
}