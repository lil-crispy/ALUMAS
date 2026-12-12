<?php
// Endpoint AJAX: consulta de cliente por NIT o numero de celular para aplicar precios mayoristas.
if (($_GET['accion'] ?? '') === 'cliente-nit') {
    header('Content-Type: application/json; charset=utf-8');
    require_once 'db.php';

    // El valor ingresado puede ser un NIT o un numero de celular.
    $documento = preg_replace('/\D+/', '', (string) ($_GET['nit'] ?? ''));

    if (strlen($documento) < 5) {
        echo json_encode(['ok' => false, 'mensaje' => 'Ingrese un NIT o numero de celular valido (minimo 5 digitos).']);
        exit;
    }

    try {
        $sql = "SELECT nombre, nit_cc, telefono, direccion, tipo_cliente
                FROM clientes
                WHERE REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(nit_cc, ''), '.', ''), '-', ''), ' ', ''), ',', '') = ?
                   OR REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(telefono, ''), '.', ''), '-', ''), ' ', ''), ',', '') = ?
                LIMIT 1";
        $stmt = $pdo->prepare($sql);
        $stmt->execute([$documento, $documento]);
        $cliente = $stmt->fetch();

        if (!$cliente) {
            echo json_encode(['ok' => true, 'encontrado' => false]);
            exit;
        }

        $esMayorista = stripos((string) $cliente['tipo_cliente'], 'mayor') !== false;

        echo json_encode([
            'ok' => true,
            'encontrado' => true,
            'mayorista' => $esMayorista,
            'cliente' => [
                'nombre' => $cliente['nombre'],
                'nit' => $cliente['nit_cc'],
                'telefono' => $cliente['telefono'],
                'direccion' => $cliente['direccion'],
                'tipo_cliente' => $cliente['tipo_cliente'],
            ],
        ]);
    } catch (PDOException $e) {
        echo json_encode(['ok' => false, 'mensaje' => 'Error consultando el cliente.']);
    }
    exit;
}
?>
<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Catálogo Virtual</title>
  <link rel="stylesheet" href="./css/aluminio.css">
  <link rel="manifest" href="manifest.json">
  <link rel="icon" type="image/svg+xml" href="./img/LOGO3.webp" />

</head>
<body>

<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <img src="./img/LOGO3.webp" alt="ALUMAS" class="brand-logo">
      <div class="brand-text">
        <strong>ALUMAS</strong>
        <span>Precios exclusivos para almacenes</span>
      </div>
    </div>
    <button class="abrir-carrito" id="btn-carrito">🛒 <span class="carrito-label">Ver Carrito</span></button>
  </div>
  <div class="aviso-catalogo">
    <span class="aviso-icono" aria-hidden="true">🔎</span>
    <p>Todo lo que ves en este catálogo es <strong>lo que tenemos disponible</strong>. Busca cualquier producto con el buscador: <strong>si aparece, es porque lo tenemos</strong>.</p>
  </div>
</header>

<div class="buscar">
  <input type="text" id="buscador" placeholder="Buscar producto..." onkeyup="filtrarProductos()">
</div>

<div class="catalogo" id="catalogo">
  <?php
  require_once 'db.php';

  function construirUrlImagenProducto($imagen) {
      $logoRespaldo = './img/LOGO3.webp';
      $imagen = trim((string) $imagen);

      if ($imagen === '') {
          return $logoRespaldo;
      }

      if (preg_match('#^https?://#i', $imagen)) {
          return $imagen;
      }

      $nombreArchivo = basename(str_replace('\\', '/', $imagen));
      if ($nombreArchivo === '') {
          return $logoRespaldo;
      }

      return '/img/productos/' . rawurlencode($nombreArchivo);
  }

  try {
      // Consulta para obtener los productos del inventario
      // Tabla 'productos' con columnas: nombre, precio_final, precio_mayorista, imagen
      $sql = "SELECT nombre, precio_final, precio_mayorista, imagen FROM productos";
      $stmt = $pdo->query($sql);

      while ($row = $stmt->fetch()) {
          $nombre = $row['nombre'];
          $precio_final = (float) $row['precio_final'];
          $precio_mayorista = (float) $row['precio_mayorista'];
          $imagen = $row['imagen'];
          $ue = '';

          // Construir una URL publica directa al servidor de imagenes.
          $ruta_web_imagen = construirUrlImagenProducto($imagen);

          // Generar atributo data-ue si existe
          $data_ue_attr = $ue ? 'data-ue="' . htmlspecialchars($ue) . '"' : '';

          // Bloque de precios (final + mayorista)
          $precios_html = '';
          if ($precio_final > 0) {
              $precios_html .= '
              <div class="precio-linea precio-final">
                <span class="precio-etiqueta">Precio final</span>
                <span class="precio-valor">$' . number_format($precio_final, 0, ',', '.') . '</span>
              </div>';
          }
          if ($precio_mayorista > 0) {
              $precios_html .= '
              <div class="precio-linea precio-mayor">
                <span class="precio-etiqueta">Precio mayorista</span>
                <span class="precio-valor">$' . number_format($precio_mayorista, 0, ',', '.') . '</span>
              </div>';
          }

          // Valor inicial del input
          $input_value = 1;

          echo '
          <div class="producto" data-nombre="' . htmlspecialchars($nombre) . '" ' . $data_ue_attr . '
               data-precio-final="' . $precio_final . '" data-precio-mayorista="' . $precio_mayorista . '">
            <img src="' . htmlspecialchars($ruta_web_imagen) . '" alt="' . htmlspecialchars($nombre) . '" loading="lazy" decoding="async" onerror="this.onerror=null;this.src=\'./img/LOGO3.webp\';">
            <div class="descripcion">' . htmlspecialchars($nombre) . '</div>
            <div class="precios">' . $precios_html . '
            </div>
            <div class="acciones">
              <input type="number" value="' . $input_value . '" min="1" aria-label="Cantidad">
              <button onclick="agregarAlCarrito(this)">Agregar</button>
            </div>
          </div>';
      }
  } catch (PDOException $e) {
      echo '<p>Error al cargar el catálogo: ' . $e->getMessage() . '</p>';
  }
  ?>
</div>


<div class="carrito-container" id="carrito">
  <div class="carrito-header">
    <span>Carrito</span>
    <button type="button" class="cerrar-carrito" id="btn-cerrar-carrito" aria-label="Cerrar carrito">&times;</button>
  </div>

  <div class="carrito-nit">
    <div class="carrito-nit-titulo">
      <span class="carrito-nit-icono" aria-hidden="true">🏷️</span>
      <span>Precios de mayorista</span>
    </div>
    <p id="carrito-nit-ayuda" class="carrito-nit-ayuda">
      Para acceder a los <strong>precios mayoristas</strong> debes estar registrado en nuestra base de datos como <strong>cliente al por mayor</strong>. Ingresa tu NIT o número de celular para verificarlo.
    </p>
    <label for="nit-cliente" class="carrito-nit-label">NIT o número de celular</label>
    <div class="carrito-nit-row">
      <input type="text" id="nit-cliente" placeholder="Escribe tu NIT o celular aquí" inputmode="numeric" autocomplete="off" aria-describedby="carrito-nit-ayuda">
      <button type="button" id="btn-consultar-nit">Consultar</button>
    </div>
    <div id="nit-estado" class="nit-estado" role="status" aria-live="polite"></div>
  </div>

  <div id="carrito-items"></div>
  <div class="carrito-total" id="total">Total: $0</div>

  <button class="btn-comprar" onclick="finalizarCompra()">Finalizar Compra</button>
</div>
<div id="notificacion" style="display:none; position:fixed; top:10px; left:50%; transform:translateX(-50%); background-color:#4CAF50; color:white; padding:10px 20px; border-radius:5px; z-index:9999; font-weight:bold;">
  EL PRODUCTO SE HA AGREGADO CORRECTAMENTE
</div>

<script>
  
  let carrito = [];
  // Modo mayorista se activa al consultar un NIT registrado como "al por mayor".
  let modoMayorista = false;
  let clienteMayorista = null;

  // Precio unitario de un item segun el modo activo (final o mayorista).
  function precioUnitario(item) {
    if (modoMayorista && item.precio_mayorista > 0) return item.precio_mayorista;
    if (item.precio_final > 0) return item.precio_final;
    return item.precio_mayorista;
  }

  // Cierra el desplegable del carrito.
  function cerrarCarrito() {
    document.getElementById('carrito').classList.remove('open');
  }

  function mostrarNotificacion(mensaje) {
    const notificacion = document.getElementById("notificacion");
    notificacion.textContent = `✅ ${mensaje}`;
    notificacion.style.display = "block";
    setTimeout(() => { notificacion.style.display = "none"; }, 3000);
  }

  function toggleCarrito() {
    document.getElementById('carrito').classList.toggle('open');
  }

  function ajustarCantidadUE(cantidad, unidades) {
    let cantidadesValidas = [];
    for (let i = 1; i <= 1000; i++) {
      unidades.forEach(ue => cantidadesValidas.push(ue * i));
    }
    return cantidadesValidas.reduce((prev, curr) =>
      Math.abs(curr - cantidad) < Math.abs(prev - cantidad) ? curr : prev
    );
  }

  function agregarAlCarrito(boton) {
    const productoDiv = boton.closest('.producto');
    const cantidadInput = productoDiv.querySelector('input[type="number"]');
    let cantidad = parseInt(cantidadInput.value) || 1;
    if (cantidad < 1) cantidad = 1;
    const imgEl = productoDiv.querySelector('img');
    const imgSrc = imgEl.src;
    const nombre = productoDiv.getAttribute('data-nombre') || productoDiv.querySelector('.descripcion').textContent;
    const precioFinal = parseFloat(productoDiv.getAttribute('data-precio-final')) || 0;
    const precioMayorista = parseFloat(productoDiv.getAttribute('data-precio-mayorista')) || 0;

    const ueData = productoDiv.getAttribute('data-ue');
    if (ueData) {
      const unidades = ueData.split(',').map(Number);
      const cantidadAjustada = ajustarCantidadUE(cantidad, unidades);
      if (cantidad !== cantidadAjustada) {
        cantidad = cantidadAjustada;
        cantidadInput.value = cantidadAjustada;
        mostrarNotificacion(`${nombre}: cantidad ajustada a ${cantidadAjustada}`);
      } else {
        mostrarNotificacion(`${nombre} se ha agregado correctamente`);
      }
    } else {
      mostrarNotificacion(`${nombre} se ha agregado correctamente`);
    }

    // Por defecto se agrega con el precio final (aun no se sabe si es ferreteria).
    carrito.push({ nombre, precio_final: precioFinal, precio_mayorista: precioMayorista, cantidad, imgSrc });
    mostrarCarrito();
    animarVueloCarrito(imgEl);
  }

  // Anima la imagen del producto "volando" hacia el boton del carrito.
  function animarVueloCarrito(imgEl) {
    const botonCarrito = document.getElementById('btn-carrito');
    if (!imgEl || !botonCarrito) return;

    const origen = imgEl.getBoundingClientRect();
    const destino = botonCarrito.getBoundingClientRect();

    const clon = imgEl.cloneNode(true);
    clon.className = 'vuelo-carrito';
    clon.style.top = origen.top + 'px';
    clon.style.left = origen.left + 'px';
    clon.style.width = origen.width + 'px';
    clon.style.height = origen.height + 'px';
    document.body.appendChild(clon);

    const deltaX = (destino.left + destino.width / 2) - (origen.left + origen.width / 2);
    const deltaY = (destino.top + destino.height / 2) - (origen.top + origen.height / 2);

    requestAnimationFrame(() => {
      clon.style.transform = `translate(${deltaX}px, ${deltaY}px) scale(.1) rotate(8deg)`;
      clon.style.opacity = '0.15';
    });

    let finalizado = false;
    const finalizar = () => {
      if (finalizado) return;
      finalizado = true;
      clon.remove();
      botonCarrito.classList.add('carrito-bump');
      setTimeout(() => botonCarrito.classList.remove('carrito-bump'), 450);
    };

    clon.addEventListener('transitionend', finalizar, { once: true });
    setTimeout(finalizar, 1000);
  }

  function eliminarDelCarrito(index) {
    carrito.splice(index, 1);
    mostrarCarrito();
  }

  function mostrarCarrito() {
    const carritoItems = document.getElementById('carrito-items');
    carritoItems.innerHTML = '';
    let total = 0;

    if (!carrito.length) {
      carritoItems.innerHTML = '<p class="carrito-vacio">Tu carrito está vacío.</p>';
      document.getElementById('total').textContent = 'Total: $0';
      return;
    }

    carrito.forEach((item, index) => {
      const precio = precioUnitario(item);
      const subtotal = precio * item.cantidad;
      total += subtotal;

      const div = document.createElement('div');
      div.className = 'carrito-item';
      div.innerHTML = `
        <img src="${item.imgSrc}" alt="${item.nombre}">
        <div class="carrito-item-details">
          <div class="carrito-item-nombre">${item.nombre}</div>
          <div class="carrito-item-precio">$${precio.toLocaleString()} x ${item.cantidad} = <strong>$${subtotal.toLocaleString()}</strong></div>
        </div>
        <button class="eliminar-item" onclick="eliminarDelCarrito(${index})" aria-label="Eliminar">🗑️</button>
      `;
      carritoItems.appendChild(div);
    });

    document.getElementById('total').textContent = `Total: $${total.toLocaleString()}`;
  }

  function filtrarProductos() {
    const inputRaw = document.getElementById('buscador').value;
    // 1. Convertir a minúsculas
    // 2. Eliminar acentos/diacríticos (á -> a, ñ se mantiene en NFD usualmente o se separa, pero para búsqueda simple funciona bien remover rango 0300-036f)
    // 3. Dividir por espacios en blanco para obtener palabras clave
    const terminos = inputRaw
        .toLowerCase()
        .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
        .split(/\s+/)
        .filter(t => t.length > 0);

    const productos = document.querySelectorAll('.producto');
    
    productos.forEach(p => {
      // Normalizar el nombre del producto de la misma forma
      const nombreOriginal = p.getAttribute('data-nombre') || '';
      const nombreNorm = nombreOriginal
          .toLowerCase()
          .normalize("NFD").replace(/[\u0300-\u036f]/g, "");

      // Estrategia "Y" (AND): El producto debe contener TODAS las palabras buscadas
      // Esto permite buscar "tubo 1" y encontrar "Tubo cuadrado de 1 pulgada" sin importar el orden
      const coincide = terminos.every(term => nombreNorm.includes(term));
      
      p.style.display = coincide ? 'flex' : 'none';
    });
  }

  // Consulta el NIT en la base de datos y activa precios mayoristas si aplica.
  async function consultarNit() {
    const input = document.getElementById('nit-cliente');
    const estado = document.getElementById('nit-estado');
    const nit = (input.value || '').replace(/\D+/g, '');

    if (nit.length < 5) {
      modoMayorista = false;
      clienteMayorista = null;
      estado.textContent = 'Ingresa un NIT o número de celular válido para consultar precios mayoristas.';
      estado.className = 'nit-estado nit-error';
      mostrarCarrito();
      return;
    }

    estado.textContent = 'Consultando...';
    estado.className = 'nit-estado';

    try {
      const resp = await fetch(`aluminio.php?accion=cliente-nit&nit=${encodeURIComponent(nit)}`);
      const data = await resp.json();

      if (!data.ok) {
        modoMayorista = false;
        clienteMayorista = null;
        estado.textContent = data.mensaje || 'No se pudo consultar el cliente.';
        estado.className = 'nit-estado nit-error';
      } else if (!data.encontrado) {
        modoMayorista = false;
        clienteMayorista = null;
        estado.textContent = 'No encontramos ese NIT o celular en nuestra base de datos. Los precios mayoristas son exclusivos para clientes registrados al por mayor. Se aplican precios finales.';
        estado.className = 'nit-estado nit-info';
      } else if (data.mayorista) {
        modoMayorista = true;
        clienteMayorista = data.cliente;
        estado.textContent = `✅ Cliente al por mayor: ${data.cliente.nombre || ''}. Precios mayoristas aplicados.`;
        estado.className = 'nit-estado nit-ok';
      } else {
        modoMayorista = false;
        clienteMayorista = null;
        estado.textContent = `Estás registrado como "${data.cliente.tipo_cliente || 'Cliente final'}". Los precios mayoristas son solo para clientes registrados al por mayor; se aplican precios finales.`;
        estado.className = 'nit-estado nit-info';
      }
    } catch (error) {
      modoMayorista = false;
      clienteMayorista = null;
      estado.textContent = 'Error de conexión al consultar el cliente.';
      estado.className = 'nit-estado nit-error';
    }

    mostrarCarrito();
  }

  function finalizarCompra() {
    if (!carrito.length) {
      alert('Tu carrito está vacío.');
      return;
    }

    let mensaje = clienteMayorista ? `*Pedido de ferretería*\n` : `*Pedido*\n`;
    if (clienteMayorista) {
      mensaje += `*Nombre:* ${clienteMayorista.nombre || ''}\n`;
      if (clienteMayorista.direccion) mensaje += `*Dirección:* ${clienteMayorista.direccion}\n`;
      if (clienteMayorista.nit) mensaje += `*NIT:* ${clienteMayorista.nit}\n`;
    }
    mensaje += `\n`;

    carrito.forEach(item => {
      const precio = precioUnitario(item);
      mensaje += `🔹 ${item.nombre} (Cant: ${item.cantidad}) - $${(precio * item.cantidad).toLocaleString()}\n`;
    });

    const total = carrito.reduce((acc, item) => acc + precioUnitario(item) * item.cantidad, 0);
    mensaje += `\n*Total: $${total.toLocaleString()}*`;

    const mensajeCodificado = encodeURIComponent(mensaje);
    const numero = "573197245235";

    // Detectar si es dispositivo móvil
    const esMovil = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent);

    if (esMovil) {
      // Abre app WhatsApp
      window.location.href = `intent://send?phone=${numero}&text=${mensajeCodificado}#Intent;scheme=smsto;package=com.whatsapp;action=android.intent.action.SENDTO;end`;
    } else {
      // Abre versión web
      window.open(`https://wa.me/${numero}?text=${mensajeCodificado}`, '_blank');
    }
  }

 document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('btn-carrito').addEventListener('click', toggleCarrito);
  document.getElementById('btn-cerrar-carrito').addEventListener('click', cerrarCarrito);
  document.getElementById('buscador').addEventListener('keyup', filtrarProductos);

  const btnConsultarNit = document.getElementById('btn-consultar-nit');
  if (btnConsultarNit) btnConsultarNit.addEventListener('click', consultarNit);

  const nitInput = document.getElementById('nit-cliente');
  if (nitInput) {
    nitInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); consultarNit(); }
    });
  }
});

</script>

<!-- Modal para imagen ampliada -->
<div id="imageModal" class="image-modal">
  <span class="close-modal">&times;</span>
  <img class="modal-content" id="imgExpanded">
  <div id="caption"></div>
</div>

<style>
/* Estilos del Modal */
.image-modal {
  display: none; 
  position: fixed; 
  z-index: 10000; /* High z-index to be on top of everything */
  padding-top: 60px; 
  left: 0;
  top: 0;
  width: 100%; 
  height: 100%; 
  overflow: auto; 
  background-color: rgba(0,0,0,0.9); 
}

.modal-content {
  margin: auto;
  display: block;
  width: 80%;
  max-width: 900px; /* Max width for desktop */
  max-height: 80vh; /* Max height to fit screen */
  object-fit: contain;
}

#caption {
  margin: auto;
  display: block;
  width: 80%;
  max-width: 700px;
  text-align: center;
  color: #ccc;
  padding: 10px 0;
  height: 150px;
  font-size: 20px;
}

.modal-content, #caption {  
  animation-name: zoom;
  animation-duration: 0.6s;
}

@keyframes zoom {
  from {transform:scale(0)} 
  to {transform:scale(1)}
}

.close-modal {
  position: absolute;
  top: 15px;
  right: 35px;
  color: #f1f1f1;
  font-size: 40px;
  font-weight: bold;
  transition: 0.3s;
  cursor: pointer;
}

.close-modal:hover,
.close-modal:focus {
  color: #bbb;
  text-decoration: none;
  cursor: pointer;
}

/* Responsive */
@media only screen and (max-width: 700px) {
  .modal-content {
    width: 100%;
  }
}
</style>

<script>
document.addEventListener('DOMContentLoaded', () => {
  // Modal Logic
  const modal = document.getElementById("imageModal");
  const modalImg = document.getElementById("imgExpanded");
  const captionText = document.getElementById("caption");
  const span = document.getElementsByClassName("close-modal")[0];

  // Attach click event to all product images
  document.querySelectorAll('.producto img').forEach(img => {
    img.style.cursor = 'pointer';
    img.title = "Click para ampliar";
    img.addEventListener('click', function() {
      modal.style.display = "block";
      modalImg.src = this.src;
      captionText.textContent = this.alt;
    });
  });

  // Close when clicking X
  span.onclick = function() { 
    modal.style.display = "none";
  }

  // Close when clicking outside the image
  modal.onclick = function(event) {
    if (event.target === modal) {
      modal.style.display = "none";
    }
  }

  // Close with Escape key
  document.addEventListener('keydown', function(event) {
    if (event.key === "Escape" && modal.style.display === "block") {
      modal.style.display = "none";
    }
  });
});
</script>

</body>
</html>
