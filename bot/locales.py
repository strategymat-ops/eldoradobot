"""User-facing text messages for the bot, organized by language.
The keys correspond to identifiers used throughout the code.
All messages are HTML-formatted for Telegram with modern visual styling.
"""

TEXTS = {
    "ru": {
        "choose_lang": "⚜️ <b>Выберите удобный язык интерфейса</b>\n🇬🇧 Please select your language\n🇪🇸 Por favor seleccione su idioma",
        "welcome": "🏰 <b>ДОБРО ПОЖАЛОВАТЬ В EL DORADO CRYPTOFARM</b> ⚜️\n\nПриветствуем в легендарной испанской крипто-империи, <b>{name}</b>!\n\n<blockquote>💎 <b>Статус:</b> Новый инвестор\n🆔 <b>ID аккаунта:</b> <code>#{user_id}</code>\n📈 <b>Пассивный доход:</b> До 1.20% ежедневно\n📥 <b>Выплаты:</b> Каждую субботу на ваш кошелёк</blockquote>\n\n⚡ <b>Поддерживаемые сети USDT:</b>\n• 🟡 <b>BEP-20 (BNB Smart Chain)</b> — комиссия сети ~$0.15\n• 🔷 <b>ERC-20 (Ethereum)</b> — надежная сеть ETH\n\nДля начала выберите тариф в меню «🖥 Тарифы» и укажите кошелёк выплат.",
        "welcome_back": "🏰 <b>С возвращением во дворец El Dorado, {name}!</b> 👑\n\n<blockquote>💰 Ваш капитал работает и приносит пассивный доход.\n📥 Выплаты производятся автоматически каждую субботу.</blockquote>\n\nБыстрый путь: «🖥 Тарифы» → «💳 Кошелек выплат» → оплата в USDT (BEP-20 или ERC-20).",
        "ref_invited": "👥 Вас пригласил партнер: <b>{name}</b>.",
        "btn_miners": "🖥 Тарифы",
        "btn_wallet": "💳 Кошелек выплат",
        "btn_profile": "👤 Кабинет",
        "btn_referral": "🔗 Партнерская программа",
        "btn_contracts": "📊 Активные контракты",
        "btn_balance": "💵 Баланс (USDT)",
        "btn_help": "ℹ️ Справка и FAQ",
        "btn_support": "💬 Служба поддержки",
        "btn_admin": "⚙️ Управление",
        "btn_lang": "🌐 Язык / Language",
        "btn_restart": "🔄 Перезапуск",
        "help_text": "🏰 <b>БАЗА ЗНАНИЙ И ГАЙД ПО EL DORADO</b> ⚜️\n\n<blockquote>💎 <b>Как работает инвестиционная платформа?</b>\nВы приобретаете инвестиционный контракт на выбранный срок, каждый день получаете процент доходности, а каждую субботу заработанные средства выводятся на ваш личный кошелёк.</blockquote>\n\n<b>1️⃣ Выбор тарифа:</b>\nОткройте раздел «🖥 Тарифы» и выберите подходящий инвестиционный пакет (от 10,000 до 1,000,000 USDT).\n\n<b>2️⃣ Привязка кошелька:</b>\nВ разделе «💳 Кошелек выплат» сохраните ваш личный USDT адрес (сети BEP-20 или ERC-20, формат <code>0x...</code>). Сюда будут приходить субботние выплаты.\n\n<b>3️⃣ Оплата контракта:</b>\nПереведите точную сумму на реквизиты бота (доступны 🟡 <b>BEP-20</b> и 🔷 <b>ERC-20</b>) и отправьте TxID или скриншот перевода.\n\n<b>4️⃣ Начисление дохода:</b>\nНачисления происходят ежедневно. В субботу сформированная сумма переводится на ваш привязанный адрес.\n\n<b>5️⃣ Партнерская сеть:</b>\nПриглашайте друзей по реферальной ссылке и получайте до 24% от их покупок + продление ваших контрактов!",
        "support_intro": "🎧 <b>Служба поддержки El Dorado 24/7</b>\n\n<blockquote>Наши специалисты готовы помочь вам по любым вопросам: пополнение, активация тарифов, выплаты и партнерская сеть.</blockquote>\n\n✍️ Напишите ваш вопрос или опишите проблему <b>одним сообщением</b> (можно прикрепить фото). Мы ответим вам прямо в этом чате в кратчайшие сроки.",
        "ticket_sent": "✅ <b>Обращение #{id} отправлено в поддержку</b>\n\nАдминистраторы уже получили ваше сообщение. Ответ поступит прямо в этот диалог. Ожидайте уведомления.",
        "profile_text": "👑 <b>ЛИЧНЫЙ КАБИНЕТ ИНВЕСТОРА</b>\n\n<blockquote>👤 <b>Инвестор:</b> {name}\n🆔 <b>ID аккаунта:</b> <code>#{user_id}</code>\n💵 <b>Доступный баланс:</b> <b>{balance:.2f} USDT</b>\n💳 <b>Кошелек выплат:</b> {wallet}</blockquote>\n\n📊 <b>Финансовые показатели:</b>\n├─ 💰 Всего заработано: <code>{earned:.2f} USDT</code>\n├─ 🛒 Инвестировано: <code>{spent:.2f} USDT</code>\n├─ 👥 Приглашено партнеров: <code>{refs}</code>\n└─ 🎟 Ваш промокод: <code>{code}</code>\n\n📜 <b>Ваши активные контракты:</b>\n{packages}",
        "balance_text": "💰 <b>УПРАВЛЕНИЕ КАПИТАЛОМ</b>\n\n<blockquote>💵 <b>Доступно к выводу:</b> {balance:.2f} USDT\n📈 <b>Общий доход:</b> {earned:.2f} USDT\n📦 <b>Вложено в контракты:</b> {spent:.2f} USDT</blockquote>\n\n🗓 <i>Субботний Cashout отправляется автоматически на привязанный кошелек.</i>\n\n📋 <b>История последних транзакций:</b>\n",
        "no_transactions": "📋 Транзакций пока не зафиксировано.",
        "referral_text": "{headline}\n\n<blockquote>👥 Приглашайте инвесторов в El Dorado CryptoFarm и получайте повышенные бонусы с каждой активированной покупки!</blockquote>\n\n🎁 <b>Множитель выплат:</b> <b>x{multiplier:.2f}</b>\n🏰 <b>Бонус за каждого приглашенного:</b> <b>+{extension_days} дней</b> к сроку ваших контрактов\n\n👑 <b>Ваша статистика:</b>\n├─ 👥 Приглашено: <b>{refs} чел.</b>\n├─ 💰 Заработано с бонусов: <b>{earned:.2f} USDT</b>\n└─ 🎟 Реферальный код: <code>{code}</code>\n\n🔗 <b>Ваша персональная ссылка:</b>\n<code>{link}</code>",
        "contracts_empty": "📊 <b>МОИ КОНТРАКТЫ</b>\n\n<blockquote>У вас пока нет активных инвестиционных контрактов.</blockquote>\n\nПерейдите в раздел «🖥 Тарифы», чтобы активировать контракт и начать получать ежедневную прибыль.",
        "contracts_title": "📊 <b>МОИ ИНВЕСТИЦИОННЫЕ КОНТРАКТЫ</b>\n\n",
        "miners_title": "🏰 <b>ИМПЕРСКАЯ КОЛЛЕКЦИЯ ТАРИФОВ EL DORADO</b> ⚜️\n\n<blockquote>Выберите подходящий контракт. Доходность начисляется ежедневно, субботние выплаты поступают на ваш кошелёк.</blockquote>\n\n⚡ <b>Поддерживается оплата:</b> 🟡 USDT BEP-20 и 🔷 USDT ERC-20.",
        "miner_detail": "<b>{name}</b>\n\n<blockquote>📝 {desc}</blockquote>\n\n📊 <b>КАРТА ДОХОДНОСТИ:</b>\n{features}\n\n⏱ Срок действия: <b>{days} дней</b>\n💵 Сумма контракта: <b>{price:.0f} USDT</b>\n\nНажмите «🛒 Купить» для перехода к оплате (BEP-20 или ERC-20).",
        "btn_buy": "🛒 Купить контракт",
           "welcome": "🏰 <b>WELCOME TO EL DORADO CRYPTOFARM</b> ⚜️\n\nWelcome to the Spanish Crypto Empire, <b>{name}</b>!\n\n<blockquote>💎 <b>Status:</b> New Investor\n🆔 <b>Account ID:</b> <code>#{user_id}</code>\n📈 <b>Passive Yield:</b> Up to 1.20% daily\n📥 <b>Payouts:</b> Every Saturday directly to your wallet</blockquote>\n\n⚡ <b>Supported USDT Networks:</b>\n• 🟡 <b>BEP-20 (BNB Smart Chain)</b> — lowest network fees (~$0.15)\n• 🔷 <b>ERC-20 (Ethereum)</b> — secure Ethereum network\n\nTo begin, browse contracts in «🖥 Tariffs» and set your payout wallet.",
        "welcome_back": "🏰 <b>Welcome back to El Dorado Palace, {name}!</b> 👑\n\n<blockquote>💰 Your capital is working and generating daily profits.\n📥 Automated payouts every Saturday.</blockquote>\n\nQuick path: «🖥 Tariffs» → «💳 Payout Wallet» → pay with USDT (BEP-20 or ERC-20).",
        "ref_invited": "👥 Invited by partner: <b>{name}</b>.",
        "btn_miners": "🖥 Tariffs",
        "btn_wallet": "💳 Payout Wallet",
        "btn_profile": "👤 Dashboard",
        "btn_referral": "🔗 Affiliate Program",
        "btn_contracts": "📊 Active Contracts",
        "btn_balance": "💵 Balance (USDT)",
        "btn_help": "ℹ️ Help & FAQ",
        "btn_support": "💬 Customer Support",
        "btn_admin": "⚙️ Management",
        "btn_lang": "🌐 Language",
        "btn_restart": "🔄 Restart",
        "help_text": "🏰 <b>EL DORADO KNOWLEDGE BASE & FAQ</b> ⚜️\n\n<blockquote>💎 <b>How does it work?</b>\nActivate an investment contract, earn daily yield rates, and receive automated Saturday cashouts to your personal wallet.</blockquote>\n\n<b>1️⃣ Choose a Tariff:</b>\nExplore «🖥 Tariffs» and select your investment package (from 10,000 to 1,000,000 USDT).\n\n<b>2️⃣ Set Payout Wallet:</b>\nIn «💳 Payout Wallet», save your USDT address (BEP-20 or ERC-20, format <code>0x...</code>). Saturday rewards will be sent here.\n\n<b>3️⃣ Pay the Contract:</b>\nTransfer the exact amount to the provided wallet (🟡 <b>BEP-20</b> or 🔷 <b>ERC-20</b>) and send TxID or proof screenshot.\n\n<b>4️⃣ Daily Accruals:</b>\nInterest accumulates daily and is paid out every Saturday.",
        "support_intro": "🎧 <b>El Dorado Support 24/7</b>\n\n<blockquote>Our team is available 24/7 to assist with deposits, contracts, payouts, and affiliate inquiries.</blockquote>\n\n✍️ Describe your question in <b>one message</b> (photos allowed). We will reply right here in this chat.",
        "ticket_sent": "✅ <b>Ticket #{id} submitted to support</b>\n\nOur team has received your inquiry. A reply will be delivered directly to this chat.",
        "profile_text": "👑 <b>INVESTOR DASHBOARD</b>\n\n<blockquote>👤 <b>Investor:</b> {name}\n🆔 <b>Account ID:</b> <code>#{user_id}</code>\n💵 <b>Available Balance:</b> <b>{balance:.2f} USDT</b>\n💳 <b>Payout Wallet:</b> {wallet}</blockquote>\n\n📊 <b>Financial Stats:</b>\n├─ 💰 Total Earned: <code>{earned:.2f} USDT</code>\n├─ 🛒 Invested: <code>{spent:.2f} USDT</code>\n├─ 👥 Invited Partners: <code>{refs}</code>\n└─ 🎟 Invite Code: <code>{code}</code>\n\n📜 <b>Active Contracts:</b>\n{packages}",
        "balance_text": "💰 <b>CAPITAL MANAGEMENT</b>\n\n<blockquote>💵 <b>Available Balance:</b> {balance:.2f} USDT\n📈 <b>Total Revenue:</b> {earned:.2f} USDT\n📦 <b>Invested in Contracts:</b> {spent:.2f} USDT</blockquote>\n\n🗓 <i>Saturday cashouts are transferred automatically to your payout wallet.</i>\n\n📋 <b>Recent Transactions:</b>\n",
        "no_transactions": "📋 No transactions recorded yet.",
        "referral_text": "{headline}\n\n<blockquote>👥 Invite partners to El Dorado CryptoFarm and earn high-tier commissions on every purchase!</blockquote>\n\n🎁 <b>Bonus Multiplier:</b> <b>x{multiplier:.2f}</b>\n🏰 <b>Join Bonus:</b> <b>+{extension_days} days</b> added to all your contracts\n\n👑 <b>Your Statistics:</b>\n├─ 👥 Invited: <b>{refs} members</b>\n├─ 💰 Affiliate Earnings: <b>{earned:.2f} USDT</b>\n└─ 🎟 Referral Code: <code>{code}</code>\n\n🔗 <b>Your Personal Referral Link:</b>\n<code>{link}</code>",
        "contracts_empty": "📊 <b>MY CONTRACTS</b>\n\n<blockquote>You have no active investment contracts yet.</blockquote>\n\nBrowse «�        "ref_bonus": "🎉 <b>Referral Bonus Received!</b>\n\nYour partner {name} completed a purchase. You earned: <b>+{bonus:.2f} USDT</b>.",
    },
    "es": {contracts": "📊 Contratos Activos",
        "btn_balance": "💵 Saldo (USDT)",
        "btn_help": "ℹ️ Ayuda & FAQ",
        "btn_support": "💬 Soporte al Cliente",
        "btn_admin": "⚙️ Gestión",
        "btn_lang": "🌐 Idioma / Language",
        "btn_restart": "🔄 Reiniciar",
        "help_text": "🏰 <b>GUÍA IMPERIAL & FAQ DE EL DORADO</b> ⚜️\n\n<blockquote>💎 <b>¿Cómo funciona?</b>\nActiva un contrato imperial, recibe rendimientos diarios y cobra automáticamente cada sábado en tu billetera personal.</blockquote>\n\n<b>1️⃣ Elige tu Plan:</b>\nEntra en «🖥 Planes» y selecciona tu paquete (desde 10,000 hasta 1,000,000 USDT).\n\n<b>2️⃣ Billetera de Cobro:</b>\nEn «💳 Billetera de Cobro», guarda tu dirección USDT (BEP-20 o ERC-20, formato <code>0x...</code>).\n\n<b>3️⃣ Pago del Contrato:</b>\nTransfiere el monto exacto a los datos proporcionados (🟡 <b>BEP-20</b> o 🔷 <b>ERC-20</b>) и envía el TxID o comprobante.",
        "support_intro": "🎧 <b>Soporte El Dorado 24/7</b>\n\n<blockquote>Nuestro equipo está disponible para ayudarte con depósitos, contratos, cobros y programa de afiliados.</blockquote>\n\n✍️ Describe tu consulta en <b>un solo mensaje</b> (puedes adjuntar foto). Te responderemos aquí mismo.",
        "ticket_sent": "✅ <b>Solicitud #{id} enviada al soporte</b>\n\nEl equipo ha recibido tu mensaje. La respuesta llegará directamente a este chat.",
        "profile_text": "👑 <b>PANEL DEL INVERSOR</b>\n\n<blockquote>👤 <b>Inversor:</b> {name}\n🆔 <b>ID de Cuenta:</b> <code>#{user_id}</code>\n💵 <b>Saldo disponible:</b> <b>{balance:.2f} USDT</b>\n💳 <b>Billetera de Cobro:</b> {wallet}</blockquote>\n\n📊 <b>Estadísticas Financieras:</b>\n├─ 💰 Total Ganado: <code>{earned:.2f} USDT</code>\n├─ 🛒 Invertido: <code>{spent:.2f} USDT</code>\n├─ 👥 Socios Invitados: <code>{refs}</code>\n└─ 🎟 Código de Invitación: <code>{code}</code>\n\n📜 <b>Tus Contratos Activos:</b>\n{packages}", <b>Payment Steps:</b>\n1. Select preferred network below (🟡 BEP-20 or 🔷 ERC-20)\n2. Copy address or scan QR code\n3. Transfer <b>exact amount {price:.0f} USDT</b>\n4. Click «📸 Send Payment Proof» and submit TxID or screenshot.",
        "send_proof": "📸 <b>PAYMENT CONFIRMATION</b>\n\nSend your <b>Transaction Hash (TxID)</b> in <code>0x...</code> format or upload a <b>screenshot of the transfer</b>.",
        "proof_received": "✅ <b>Payment under verification</b>\n\nOrder #{id} has been submitted to the admin team. Once verified on blockchain, your contract will be activated.",
        "invalid_proof": "❌ Please send a valid TxID formatted as <code>0x...</code> or upload a screenshot.",
        "purchase_cancelled": "❌ Order #{id} cancelled. You can choose another contract from the menu.",
        "lang_changed": "🇬🇧 Language changed to English.",
        "admin_notify": "💰 <b>NEW PAYMENT #{id}</b>\n\n👤 User: {user_name} (@{username})\n💻 Tariff: {package_name}\n💵 Amount: {amount:.0f} USDT",
        "payment_confirmed": "✅ <b>Payment Confirmed!</b> ⚜️\n\nContract <b>{package_name}</b> activated for <b>{days} days</b>.\nFirst reward will be credited tomorrow!",
        "payment_rejected": "❌ <b>Payment rejected for order #{id}.</b>\n\nPlease contact customer support if you need assistance.",
        "ref_bonus": "🎉 <b>Referral Bonus Received!</b>\n\nYour partner {name} completed a purchase. You earned: <b>+{bonus:.2f} USDT</b>.",
    },
    "es": {
        "choose_lang": "⚜️ <b>Por favor seleccione su idioma preferido</b>\n🇷🇺 Пожалуйста, выберите язык\n🇬🇧 Please select your language",
        "welcome": "🏰 <b>¡BIENVENIDO A EL DORADO CRYPTOFARM!</b> ⚜️\n\n¡Bienvenido al Imperio Cripto Español, <b>{name}</b>!\n\n<blockquote>💎 <b>Estado:</b> Nuevo Inversor\n📈 <b>Rendimiento pasivo:</b> Hasta 1.20% diario\n📥 <b>Cobros:</b> Cada sábado directo a tu billetera</blockquote>\n\n⚡ <b>Redes USDT aceptadas:</b>\n• 🟡 <b>BEP-20 (BNB Smart Chain)</b> — comisiones mínimas (~$0.15)\n• 🔷 <b>ERC-20 (Ethereum)</b> — red segura de Ethereum\n\nPara comenzar, explora los planes en «🖥 Planes» y configura tu billetera de cobro.",
        "welcome_back": "🏰 <b>¡Bienvenido de nuevo al Palacio El Dorado, {name}!</b> 👑\n\n<blockquote>💰 Tu capital está trabajando y generando dividendos diarios.\n📥 Pagos automatizados todos los sábados.</blockquote>\n\nRuta rápida: «🖥 Planes» → «💳 Billetera de Cobro» → pagar con USDT (BEP-20 o ERC-20).",
        "ref_invited": "👥 Invitado por el socio: <b>{name}</b>.",
        "btn_miners": "🖥 Planes",
        "btn_wallet": "💳 Billetera de Cobro",
        "btn_profile": "👤 Mi Panel",
        "btn_referral": "🔗 Programa de Afiliados",
        "btn_contracts": "📊 Contratos Activos",
        "btn_balance": "💵 Saldo (USDT)",
        "btn_help": "ℹ️ Ayuda & FAQ",
        "btn_support": "💬 Soporte al Cliente",
        "btn_admin": "⚙️ Gestión",
        "btn_lang": "🌐 Idioma / Language",
        "btn_restart": "🔄 Reiniciar",
        "help_text": "🏰 <b>GUÍA IMPERIAL & FAQ DE EL DORADO</b> ⚜️\n\n<blockquote>💎 <b>¿Cómo funciona?</b>\nActiva un contrato imperial, recibe rendimientos diarios y cobra automáticamente cada sábado en tu billetera personal.</blockquote>\n\n<b>1️⃣ Elige tu Plan:</b>\nEntra en «🖥 Planes» y selecciona tu paquete (desde 10,000 hasta 1,000,000 USDT).\n\n<b>2️⃣ Billetera de Cobro:</b>\nEn «💳 Billetera de Cobro», guarda tu dirección USDT (BEP-20 o ERC-20, formato <code>0x...</code>).\n\n<b>3️⃣ Pago del Contrato:</b>\nTransfiere el monto exacto a los datos proporcionados (🟡 <b>BEP-20</b> o 🔷 <b>ERC-20</b>) y envía el TxID o comprobante.",
        "support_intro": "🎧 <b>Soporte El Dorado 24/7</b>\n\n<blockquote>Nuestro equipo está disponible para ayudarte con depósitos, contratos, cobros y programa de afiliados.</blockquote>\n\n✍️ Describe tu consulta en <b>un solo mensaje</b> (puedes adjuntar foto). Te responderemos aquí mismo.",
        "ticket_sent": "✅ <b>Solicitud #{id} enviada al soporte</b>\n\nEl equipo ha recibido tu mensaje. La respuesta llegará directamente a este chat.",
        "profile_text": "👑 <b>PANEL DEL INVERSOR</b>\n\n<blockquote>👤 <b>Inversor:</b> {name}\n💵 <b>Saldo disponible:</b> <b>{balance:.2f} USDT</b>\n💳 <b>Billetera de Cobro:</b> {wallet}</blockquote>\n\n📊 <b>Estadísticas Financieras:</b>\n├─ 💰 Total Ganado: <code>{earned:.2f} USDT</code>\n├─ 🛒 Invertido: <code>{spent:.2f} USDT</code>\n├─ 👥 Socios Invitados: <code>{refs}</code>\n└─ 🎟 Código de Invitación: <code>{code}</code>\n\n📜 <b>Tus Contratos Activos:</b>\n{packages}",
        "balance_text": "💰 <b>GESTIÓN DE CAPITAL</b>\n\n<blockquote>💵 <b>Saldo disponible:</b> {balance:.2f} USDT\n📈 <b>Total Ganado:</b> {earned:.2f} USDT\n📦 <b>Invertido en Contratos:</b> {spent:.2f} USDT</blockquote>\n\n🗓 <i>Los pagos del sábado se envían automáticamente a tu billetera vinculada.</i>\n\n📋 <b>Últimas Transacciones:</b>\n",
        "no_transactions": "📋 Sin transacciones aún.",
        "referral_text": "{headline}\n\n<blockquote>👥 ¡Invita a nuevos inversores a El Dorado CryptoFarm y gana altas comisiones por cada compra confirmada!</blockquote>\n\n🎁 <b>Multiplicador de Pagos:</b> <b>x{multiplier:.2f}</b>\n🏰 <b>Bono por socio:</b> <b>+{extension_days} días</b> añadidos a tus contratos activos\n\n👑 <b>Tus Estadísticas:</b>\n├─ 👥 Invitados: <b>{refs} personas</b>\n├─ 💰 Ganancias de Afiliados: <b>{earned:.2f} USDT</b>\n└─ 🎟 Código de Referido: <code>{code}</code>\n\n🔗 <b>Tu Enlace Personal:</b>\n<code>{link}</code>",
        "contracts_empty": "📊 <b>MIS CONTRATOS</b>\n\n<blockquote>No tienes contratos activos en este momento.</blockquote>\n\nVisita «🖥 Planes» para activar uno y empezar a generar dividendos diarios.",
        "contracts_title": "📊 <b>MIS CONTRATOS ACTIVOS</b>\n\n",
        "miners_title": "🏰 <b>COLECCIÓN IMPERIAL DE PLANES EL DORADO</b> ⚜️\n\n<blockquote>Selecciona tu plan. Los rendimientos se acreditan a diario y los cobros se envían los sábados.</blockquote>\n\n⚡ <b>Redes aceptadas:</b> 🟡 USDT BEP-20 y 🔷 USDT ERC-20.",
        "miner_detail": "<b>{name}</b>\n\n<blockquote>📝 {desc}</blockquote>\n\n📊 <b>MAPA DE RENDIMIENTO:</b>\n{features}\n\n⏱ Duración: <b>{days} días</b>\n💵 Precio: <b>{price:.0f} USDT</b>\n\nPresiona «🛒 Comprar Plan» para pagar (BEP-20 o ERC-20).",
        "btn_buy": "🛒 Comprar Plan",
        "btn_back_miners": "◀️ Volver a Planes",
        "wallet_required": "💳 <b>BILLETERA DE COBRO REQUERIDA</b>\n\n<blockquote>Antes de comprar, vincula tu billetera USDT. Los pagos del sábado se enviarán a esta dirección.</blockquote>\n\nRedes compatibles: 🟡 <b>BEP-20 (BSC)</b> y 🔷 <b>ERC-20 (ETH)</b> (formato <code>0x...</code>).",
        "wallet_prompt": "💳 <b>INGRESA TU BILLETERA USDT DE COBRO</b>\n\nEnvía tu dirección de 🟡 <b>BEP-20 (BSC)</b> o 🔷 <b>ERC-20 (Ethereum)</b> en formato <code>0x...</code>.\n\n<blockquote>⚠️ Verifica bien la dirección. Los pagos del sábado se enviarán aquí.</blockquote>",
        "wallet_saved": "✅ <b>Billetera de cobro guardada con éxito!</b>\n\n<blockquote>Dirección: <code>{wallet}</code></blockquote>\nYa puedes proceder a comprar tu plan.",
        "buy_text": "🏰 <b>FACTURA DE COMPRA #{id}</b> ⚜️\n\n<blockquote>📌 <b>Plan:</b> {name}\n💵 <b>Monto a transferir:</b> <code>{price:.0f} USDT</code>\n💳 <b>Tu Billetera de Cobro:</b> <code>{user_wallet}</code></blockquote>\n\n⚡ <b>Pasos para pagar:</b>\n1. Elige tu red favorita abajo (🟡 BEP-20 o 🔷 ERC-20)\n2. Copia la dirección o escanea el QR\n3. Envía el <b>monto exacto {price:.0f} USDT</b>\n4. Presiona «📸 Enviar comprobante de pago» y envía el TxID o captura.",
        "send_proof": "📸 <b>COMPROBANTE DE PAGO</b>\n\nEnvía el <b>Hash de Transacción (TxID)</b> tipo <code>0x...</code> o sube una <b>captura de pantalla</b> del pago.",
        "proof_received": "✅ <b>Pago en verificación</b>\n\nEl pedido #{id} ha sido enviado a los administradores. Tras confirmarse en blockchain, tu contrato se activará.",
        "invalid_proof": "❌ Envía un TxID válido formato <code>0x...</code> o una captura.",
        "purchase_cancelled": "❌ Pedido #{id} cancelado.",
        "lang_changed": "🇪🇸 Idioma cambiado a español.",
        "admin_notify": "💰 <b>NUEVO PAGO #{id}</b>\n\n👤 Usuario: {user_name} (@{username})\n💻 Plan: {package_name}\n💵 Monto: {amount:.0f} USDT",
        "payment_confirmed": "✅ <b>¡Pago Confirmado!</b> ⚜️\n\nTu plan <b>{package_name}</b> fue activado por <b>{days} días</b>.",
        "payment_rejected": "❌ <b>Pago del pedido #{id} rechazado.</b> Contacta a soporte si necesitas ayuda.",
        "ref_bonus": "🎉 <b>¡Bono de Referido recibido!</b>\n\nTu socio {name} realizó una compra. Has ganado: <b>+{bonus:.2f} USDT</b>.",
    }
}


def get_text(lang: str, key: str, **kwargs) -> str:
    """Retrieve a formatted text string for the given language and key.
    If the language is missing, fallback to Russian.
    """
    lang = lang if lang in TEXTS else "ru"
    text = TEXTS[lang].get(key, TEXTS["ru"].get(key, key))
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text


def get_all_menu_buttons() -> list[str]:
    buttons = []
    for lang in TEXTS:
        for btn in (
            "btn_miners", "btn_wallet", "btn_profile", "btn_referral",
            "btn_contracts", "btn_balance", "btn_help", "btn_support",
            "btn_admin", "btn_lang", "btn_restart"
        ):
            if btn in TEXTS[lang]:
                buttons.append(TEXTS[lang][btn])
    return buttons
